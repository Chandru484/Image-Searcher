"""Stage 3.70B — bounded, non-blocking AI re-verification of cached results.

Cache hits return instantly. When AI_VERIFY_ON_SEARCH=true, eligible cached
images (missing or stale ai_* metadata) are verified in a background task
through the existing AIProviderManager (Groq -> Gemini, free tier only),
then persisted back into the same MongoDB document via positional updates.

Guarantees:
- At most AI_VERIFY_MAX_IMAGES verifications per query per run.
- Per-document asyncio lock + fresh-doc re-check prevent duplicate
  verification across concurrent requests.
- Fresh results are reused; rejected/stale verifications expire after
  AI_VERIFY_CACHE_TTL_DAYS or when the query identity changes.
- Provider/infra failures never mark images as verified and never remove
  cached results.
"""
import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional

from app.services.image_ranker import _extract_sizes
from app.services.query_processor import normalize_text

logger = logging.getLogger("store_image_finder.services.ai_cache_verifier")

_locks: Dict[str, asyncio.Lock] = {}
_inflight: set = set()


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def ai_verify_on_search() -> bool:
    return os.getenv("AI_VERIFY_ON_SEARCH", "false").lower() == "true"


def verification_identity(query_info) -> str:
    """Stable identity of what was verified: normalized product name, brand,
    variant terms and every requested package size."""
    norm = normalize_text(
        getattr(query_info, "normalized_query", "")
        or getattr(query_info, "raw_query", "")
        or ""
    )
    brand = normalize_text(getattr(query_info, "brand", "") or "")
    terms = normalize_text(" ".join(getattr(query_info, "product_terms", None) or []))
    sizes = "|".join(sorted(_extract_sizes(getattr(query_info, "raw_query", "") or "")))
    return f"{norm}|{brand}|{terms}|{sizes}"


def verification_query(query_info) -> str:
    """Query string sent to the vision model: raw query plus explicit
    brand/variant/size context so the verdict is identity-aware."""
    base = (
        getattr(query_info, "raw_query", "")
        or getattr(query_info, "normalized_query", "")
        or ""
    ).strip()
    extras = []
    brand = (getattr(query_info, "brand", None) or "").strip()
    if brand:
        extras.append(f"brand: {brand}")
    terms = " ".join(getattr(query_info, "product_terms", None) or []).strip()
    if terms:
        extras.append(f"variant: {terms}")
    sizes = sorted(_extract_sizes(getattr(query_info, "raw_query", "") or ""))
    if sizes:
        extras.append(f"size: {', '.join(sizes)}")
    if not extras:
        return base
    return f"{base} ({'; '.join(extras)})" if base else "; ".join(extras)


def _verified_at(img: dict) -> float:
    try:
        return float(img.get("ai_verified_at") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def is_verification_fresh(img: dict, identity: str, now: Optional[float] = None) -> bool:
    """A stored verdict counts only when it exists, was computed against the
    same query identity, and has not expired."""
    if img.get("ai_verified") is None:
        return False
    if (img.get("ai_verification_key") or "") != identity:
        return False
    ttl_days = _env_float("AI_VERIFY_CACHE_TTL_DAYS", 30.0)
    if ttl_days <= 0:
        return True
    ts = _verified_at(img)
    if ts <= 0:
        # Verdicts written before timestamps existed are treated as fresh
        # only within a conservative window is unknowable; accept them.
        return True
    now = time.time() if now is None else now
    return (now - ts) <= ttl_days * 86400.0


def needs_verification(img: dict, identity: str) -> bool:
    """Eligible for (re)verification: no verdict at all, wrong identity, or
    expired verdict. Fresh rejections are NOT re-verified."""
    return not is_verification_fresh(img, identity)


def _img_field(img, name):
    if isinstance(img, dict):
        return img.get(name)
    return getattr(img, name, None)


def is_ai_rejected(img, min_confidence: Optional[float] = None) -> bool:
    """Same rule as the live path: a confident negative verdict excludes the
    image. Infra-failed/absent verdicts never reject. Accepts dicts or
    ImageResult models."""
    if _img_field(img, "ai_verified") is not False:
        return False
    min_conf = (
        min_confidence
        if min_confidence is not None
        else _env_float("AI_REJECT_MIN_CONFIDENCE", 0.60)
    )
    try:
        conf = float(_img_field(img, "ai_confidence") or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    return conf >= min_conf


def _lock_for(key: str) -> asyncio.Lock:
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


def _doc_key(doc: dict) -> str:
    doc_id = doc.get("_id") or doc.get("id")
    if doc_id is not None:
        return str(doc_id)
    return "|".join([
        (doc.get("normalized_query") or "").strip().lower(),
        str(bool(doc.get("unbranded_only", False))),
        (doc.get("category") or "").strip().lower(),
    ])


def _verdict_fields(res, identity: str) -> Dict[str, Any]:
    """Map an AIVerificationResult onto persisted ai_* fields."""
    return {
        "ai_verified": bool(res.is_relevant),
        "ai_confidence": res.confidence,
        "ai_product_match": getattr(res, "product_match", None),
        "ai_brand_match": getattr(res, "brand_match", None),
        "ai_category_match": getattr(res, "category_match", None),
        "ai_reasoning": getattr(res, "reasoning", None),
        "ai_detected_variant": getattr(res, "detected_variant", None),
        "ai_detected_size": getattr(res, "detected_size", None),
        "ai_packaging_visible": getattr(res, "packaging_visible", None),
        "ai_catalogue_quality": getattr(res, "catalogue_quality", None),
        "ai_rejection_reason": getattr(res, "rejection_reason", None),
        "ai_verification_key": identity,
        "ai_verified_at": time.time(),
    }


async def run_cached_ai_verification(
    doc: dict,
    query_info,
    ai_manager,
    doc_getter=None,
) -> int:
    """Verify eligible cached images and persist verdicts. Returns the number
    of images persisted. Never raises; all failures are logged and ignored.

    doc_getter: optional callable returning the freshest document dict; used
    under the per-document lock so concurrent requests do not duplicate work.
    """
    try:
        if not ai_manager or not getattr(ai_manager, "is_enabled", False):
            return 0
        if not ai_verify_on_search():
            return 0

        identity = verification_identity(query_info)
        max_n = max(1, _env_int("AI_VERIFY_MAX_IMAGES", 3))
        timeout = max(5.0, _env_float("AI_VERIFY_TIMEOUT", 25.0))

        lock = _lock_for(_doc_key(doc))
        async with lock:
            # Re-read under the lock: a concurrent request may already have
            # persisted verdicts while we waited.
            fresh_doc = doc
            if doc_getter is not None:
                try:
                    fresh_doc = doc_getter() or doc
                except Exception:
                    fresh_doc = doc

            images = [i for i in (fresh_doc.get("images") or []) if isinstance(i, dict)]
            eligible = [
                img for img in images
                if img.get("image_url") and needs_verification(img, identity)
            ][:max_n]
            if not eligible:
                return 0

            vquery = verification_query(query_info)
            category = getattr(query_info, "category", "") or fresh_doc.get("category") or ""
            brand = getattr(query_info, "brand", None) or fresh_doc.get("brand")

            try:
                results = await asyncio.wait_for(
                    ai_manager.verify_batch(
                        images=[{"image_url": img["image_url"]} for img in eligible],
                        query=vquery,
                        category=category,
                        brand=brand,
                    ),
                    timeout=timeout,
                )
            except Exception as e:
                logger.warning("Cached AI verification skipped: %s", e)
                return 0

            from app.database.mongodb import update_cached_image_ai_fields

            persisted = 0
            for img, res in zip(eligible, results or []):
                if res is None or getattr(res, "infra_error", False):
                    continue
                fields = _verdict_fields(res, identity)
                if update_cached_image_ai_fields(fresh_doc, img["image_url"], fields):
                    persisted += 1
                # Mirror onto the caller's snapshot so immediate tests/reads agree.
                img.update(fields)
            if persisted:
                logger.info(
                    "Cached AI verification persisted %d/%d image(s) for %s",
                    persisted, len(eligible),
                    getattr(query_info, "normalized_query", "") or "query",
                )
            return persisted
    except Exception as e:
        logger.warning("Cached AI verification failed: %s", type(e).__name__)
        return 0


def has_eligible_cached_images(doc: dict, query_info, max_n: Optional[int] = None) -> bool:
    """Cheap synchronous check: does the doc have images needing verification?
    Used to avoid scheduling a task when everything is already fresh."""
    if not ai_verify_on_search():
        return False
    identity = verification_identity(query_info)
    limit = max_n if max_n is not None else _env_int("AI_VERIFY_MAX_IMAGES", 3)
    count = 0
    for img in doc.get("images") or []:
        if not isinstance(img, dict) or not img.get("image_url"):
            continue
        if needs_verification(img, identity):
            count += 1
            if count >= max(1, limit):
                return True
    return False


def schedule_cached_ai_verification(
    doc: dict,
    query_info,
    ai_manager,
    doc_getter=None,
) -> Optional[asyncio.Task]:
    """Fire-and-forget background verification for a cache hit. Returns the
    task (mainly for tests); the API response never waits on it."""
    if not ai_verify_on_search():
        return None
    if not ai_manager or not getattr(ai_manager, "is_enabled", False):
        return None
    if not (doc.get("images") or []):
        return None

    task = asyncio.create_task(
        run_cached_ai_verification(doc, query_info, ai_manager, doc_getter)
    )
    _inflight.add(task)
    task.add_done_callback(_inflight.discard)
    return task
