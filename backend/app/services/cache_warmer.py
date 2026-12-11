"""Stage 3.63 — local bulk image-cache warmer.

Runs the PRODUCTION validation pipeline (query processing, DDGS provider,
optional local SearXNG, URL validation, dedupe, image_ranker >= 0.70,
image_assessment metadata) and writes only accepted results into the shared
MongoDB Atlas cache that Render serves. It never lowers thresholds, never
fabricates metadata, and never replaces a sufficient cache entry with a
weaker one.

This module holds the testable core; the CLI lives in
backend/scripts/warm_image_cache.py.
"""

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from app.database.mongodb import (
    filter_cached_images,
    find_cached_search,
    is_mongo_connected,
    save_search_response_to_mongo,
)
from app.providers.ddgs import DDGSImageProvider
from app.services.image_ranker import rank_and_filter_results
from app.services.image_validator import (
    deduplicate_results,
    is_image_displayable,
    is_valid_url_syntax,
)
from app.services.query_processor import process_query
from app.services.telemetry import query_label

logger = logging.getLogger("store_image_finder.cache_warmer")

DEFAULT_MIN_CACHED = 3
DEFAULT_MAX_ATTEMPTS = 2
SEARXNG_TIMEOUT = 45.0


@dataclass
class WarmOutcome:
    query: str
    status: str = "pending"          # skipped_sufficient | written | improved | partial | failed
    cached_before: int = 0
    accepted_new: int = 0
    saved: bool = False
    attempts: int = 0
    sources: Dict[str, int] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "status": self.status,
            "cached_before": self.cached_before,
            "accepted_new": self.accepted_new,
            "saved": self.saved,
            "attempts": self.attempts,
            "sources": self.sources,
            "error": self.error,
        }


def read_product_list(path: str) -> List[str]:
    """Read queries from a TXT (one per line) or CSV (first column / 'query' header)."""
    products: List[str] = []
    seen = set()
    lower = path.lower()
    with open(path, "r", encoding="utf-8-sig") as fh:
        if lower.endswith(".csv"):
            import csv
            for row in csv.reader(fh):
                if not row:
                    continue
                cell = row[0].strip()
                if cell.lower() in ("query", "product", "name", ""):
                    continue
                if cell and cell not in seen:
                    seen.add(cell)
                    products.append(cell)
        else:
            for line in fh:
                cell = line.strip()
                if cell and not cell.startswith("#") and cell not in seen:
                    seen.add(cell)
                    products.append(cell)
    return products


def load_state(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_state(path: str, state: Dict[str, Any]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, path)


async def _searxng_candidates(
    client: httpx.AsyncClient,
    searxng_url: str,
    query: str,
    limit: int,
) -> List[dict]:
    """Fetch image candidates from a local SearXNG JSON endpoint."""
    try:
        resp = await client.get(
            f"{searxng_url.rstrip('/')}/search",
            params={"q": query, "format": "json", "categories": "images"},
            timeout=SEARXNG_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning("SearXNG fetch failed for %s: %s", query_label(query), e)
        return []

    out = []
    for item in (data.get("results") or [])[: limit * 4]:
        img = item.get("img_src")
        if not img:
            continue
        title = item.get("title") or ""
        out.append({
            "product_name": title[:60] if len(title) > 60 else title,
            "brand": None,
            "category": "",
            "image_url": img,
            "thumbnail_url": item.get("thumbnail_src") or img,
            "source": "SearXNG Images",
            "source_url": item.get("url") or "",
            "license": "",
            "creator": item.get("author") or "",
            "resolution": item.get("resolution") or "",
            "is_unbranded": True,
        })
    return out


async def _collect_candidates(
    client: httpx.AsyncClient,
    query: str,
    query_info,
    limit: int,
    ddgs_provider: DDGSImageProvider,
    searxng_url: Optional[str],
) -> List[dict]:
    """DDGS (production provider) + optional local SearXNG, merged raw."""
    tasks = [
        ddgs_provider.search(client=client, query=query, query_info=query_info, limit=limit * 2)
    ]
    if searxng_url:
        tasks.append(_searxng_candidates(client, searxng_url, query, limit))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    merged: List[dict] = []
    for r in results:
        if isinstance(r, list):
            merged.extend(r)
        elif isinstance(r, Exception):
            logger.warning("warmer provider error for %s: %s", query_label(query), r)
    return merged


async def warm_product(
    query: str,
    *,
    min_cached: int = DEFAULT_MIN_CACHED,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    limit: int = 5,
    searxng_url: Optional[str] = None,
    verify_images: bool = True,
    ddgs_provider: Optional[DDGSImageProvider] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> WarmOutcome:
    """
    Warm the shared cache for one product query.

    - Checks the cache first; skips when >= min_cached valid entries exist.
    - Otherwise collects DDGS (+ optional SearXNG) candidates, runs the
      unchanged production ranker, optionally drops dead image URLs, and
      saves ONLY when the new accepted set is larger than what is cached.
    - Returns a WarmOutcome; never raises for provider failures.
    """
    outcome = WarmOutcome(query=query)
    if not is_mongo_connected():
        outcome.status = "failed"
        outcome.error = "mongodb not connected"
        return outcome

    query_info = process_query(query)
    norm_q = query_info.normalized_query

    # --- cache check -------------------------------------------------------
    cached_doc = find_cached_search(
        query=query,
        normalized_query=norm_q,
        unbranded_only=False,
        category=query_info.category,
    )
    existing = filter_cached_images(
        (cached_doc or {}).get("images", []), limit=10, query_info=query_info
    ) if cached_doc else []
    outcome.cached_before = len(existing)

    if len(existing) >= min_cached:
        outcome.status = "skipped_sufficient"
        return outcome

    provider = ddgs_provider or DDGSImageProvider()
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(follow_redirects=True, timeout=30.0)

    best: List[Any] = []
    try:
        for attempt in range(1, max_attempts + 1):
            outcome.attempts = attempt
            raw = await _collect_candidates(
                client, query, query_info, limit, provider, searxng_url
            )
            valid = [i for i in raw if is_valid_url_syntax(i.get("image_url"))]
            deduped = deduplicate_results(valid)
            ranked = rank_and_filter_results(
                raw_results=deduped, query_info=query_info,
                limit=min(limit + 4, 10),
            )

            if verify_images and ranked:
                # Same displayability contract as the live endpoint: drop
                # dead image URLs before they ever reach the cache.
                keep = await asyncio.gather(
                    *[is_image_displayable(client, r.image_url) for r in ranked]
                )
                ranked = [r for r, ok in zip(ranked, keep) if ok]

            outcome.accepted_new = len(ranked[:limit])
            for r in ranked[:limit]:
                name = (r.source or "unknown").strip() or "unknown"
                outcome.sources[name] = outcome.sources.get(name, 0) + 1

            if len(ranked[:limit]) > len(best):
                best = ranked[:limit]
            if len(best) >= min_cached:
                break
            if attempt < max_attempts:
                await asyncio.sleep(2.0)
    finally:
        if owns_client:
            await client.aclose()

    # --- write decision: never downgrade a decent cache entry --------------
    if len(best) > len(existing):
        saved = save_search_response_to_mongo({
            "query": query,
            "normalized_query": norm_q,
            "original_query": query,
            "translated_query": query_info.translated_query,
            "brand": query_info.brand,
            "category": query_info.category,
            "detected_language": query_info.detected_language,
            "unbranded_only": False,
            "images": [r.model_dump() for r in best],
        })
        outcome.saved = bool(saved)
        outcome.status = "written" if outcome.cached_before == 0 else "improved"
        if not saved:
            outcome.status = "partial"
            outcome.error = "save_search_response_to_mongo returned False"
    elif best:
        outcome.status = "partial"
        outcome.error = (
            f"new accepted ({len(best)}) did not exceed cached ({len(existing)}); "
            "existing cache kept"
        )
    else:
        outcome.status = "partial"
        outcome.error = "no acceptable candidates found"

    return outcome


async def warm_batch(
    queries: List[str],
    *,
    state_path: Optional[str] = None,
    concurrency: int = 1,
    **kwargs,
) -> List[WarmOutcome]:
    """Warm a list of queries with bounded concurrency and resumable state."""
    state = load_state(state_path) if state_path else {}
    pending = []
    for q in queries:
        entry = state.get(q)
        if entry and entry.get("status") in ("written", "improved", "skipped_sufficient"):
            continue  # resume: completed work is not repeated
        pending.append(q)

    sem = asyncio.Semaphore(max(1, concurrency))
    outcomes: List[WarmOutcome] = []

    async def one(q: str) -> WarmOutcome:
        async with sem:
            try:
                return await warm_product(q, **kwargs)
            except Exception as e:
                logger.warning("warm_product failed for %s: %s", query_label(q), e)
                return WarmOutcome(query=q, status="failed", error=str(e))

    results = await asyncio.gather(*[one(q) for q in pending])
    outcomes.extend(results)

    if state_path:
        for o in outcomes:
            state[o.query] = {**o.to_dict(), "ts": time.time()}
        save_state(state_path, state)

    return outcomes
