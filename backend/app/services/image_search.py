import logging
import asyncio
import os
import time
from typing import List, Optional
import httpx

from app.schemas.image_schema import ImageResult, SearchResponse
from app.services.query_processor import process_query
from app.services.image_validator import (
    deduplicate_results,
    is_valid_url_syntax,
    score_image_quality,
)
from app.services.image_ranker import (
    ai_verdict_contradicts_query,
    diagnose_candidates,
    is_recoverable_title_gap,
    rank_and_filter_results,
)
from app.services.image_assessment import assess_result
from app.services.image_quality import apply_secondary_quality_ranking
from app.services.ai_cache_verifier import verification_identity
from app.services.image_search_manager import ImageSearchManager
from app.providers.base import BaseImageProvider
from app.services.query_processor import ProcessedQuery
from app.services.telemetry import log_search_event, query_label
from app.thresholds import SEARCH_TIMEOUT_GRACE_SECONDS, SEARCH_TIMEOUT_SECONDS

logger = logging.getLogger("store_image_finder.search")

# Overall search budget. The manager uses the same value to stop starting new
# fallback phases in time, so an outer timeout does not discard partial results.
SEARCH_TIMEOUT = SEARCH_TIMEOUT_SECONDS  # seconds
VALIDATION_TIMEOUT = 3.0  # seconds per image
DISPLAY_CHECK_TIMEOUT = 4.0  # seconds for the image load and background check
WHITE_BACKGROUND_MIN = 0.45  # minimum white border ratio for a clean product shot
MAX_VALIDATION_CONCURRENT = 3  # max parallel validations


class ImageSearchService:
    def __init__(self):
        self.manager = ImageSearchManager()

    def select_providers(self, query_info: ProcessedQuery, unbranded_only: bool = False) -> List[BaseImageProvider]:
        """Backward compatibility: return list of provider instances for testing."""
        configs = self.manager.get_providers_for_category(query_info, unbranded_only)
        return [c.provider for c in configs]

    async def _apply_optional_ai_verification(self, results, query_info) -> None:
        """Populate ai_* fields on the top-N results when explicitly enabled.

        Guards: AI_VERIFY_ON_SEARCH=true, AI manager configured, bounded
        image count (AI_VERIFY_MAX_IMAGES, default 3) and a hard overall
        timeout (AI_VERIFY_TIMEOUT, default 25s). Any failure leaves all
        ai_* fields None - deterministic identity checks remain authoritative.
        """
        if os.getenv("AI_VERIFY_ON_SEARCH", "false").lower() != "true":
            return
        mgr = getattr(self.manager, "ai_manager", None)
        if not mgr or not mgr.is_enabled or not results:
            return
        try:
            max_n = max(1, int(os.getenv("AI_VERIFY_MAX_IMAGES", "3")))
            timeout = max(5.0, float(os.getenv("AI_VERIFY_TIMEOUT", "25")))
        except ValueError:
            return
        targets = results[:max_n]
        try:
            ai_results = await asyncio.wait_for(
                mgr.verify_batch(
                    images=[{"image_url": r.image_url} for r in targets],
                    query=query_info.raw_query,
                    category=query_info.category or "",
                    brand=query_info.brand,
                ),
                timeout=timeout,
            )
        except Exception as e:
            logger.warning("Optional AI verification skipped: %s", e)
            return
        for r, res in zip(targets, ai_results or []):
            if res is None or getattr(res, "infra_error", False):
                continue
            r.ai_verified = res.is_relevant
            r.ai_confidence = res.confidence
            r.ai_product_match = res.product_match
            r.ai_brand_match = res.brand_match
            r.ai_category_match = res.category_match
            r.ai_reasoning = res.reasoning
            if hasattr(r, "ai_detected_variant"):
                r.ai_detected_variant = getattr(res, "detected_variant", None)
            if hasattr(r, "ai_detected_size"):
                r.ai_detected_size = getattr(res, "detected_size", None)
            if hasattr(r, "ai_packaging_visible"):
                r.ai_packaging_visible = getattr(res, "packaging_visible", None)
            if hasattr(r, "ai_catalogue_quality"):
                r.ai_catalogue_quality = getattr(res, "catalogue_quality", None)
            if hasattr(r, "ai_rejection_reason"):
                r.ai_rejection_reason = getattr(res, "rejection_reason", None)
            if hasattr(r, "ai_verification_key"):
                r.ai_verification_key = verification_identity(query_info)
            if hasattr(r, "ai_verified_at"):
                r.ai_verified_at = time.time()

    async def _recover_with_ai_verification(
        self,
        deduped: List[dict],
        already_urls: set,
        query_info: ProcessedQuery,
        max_recover: int,
    ) -> List[ImageResult]:
        """Recover genuine candidates rejected solely for insufficient title
        evidence, only when AI_VERIFY_ON_SEARCH=true and AI confirms identity
        without contradicting brand/size/product rules."""
        if os.getenv("AI_VERIFY_ON_SEARCH", "false").lower() != "true" or max_recover <= 0:
            return []
        mgr = getattr(self.manager, "ai_manager", None)
        if not mgr or not mgr.is_enabled:
            return []

        eligible = [
            item for item in deduped
            if item.get("image_url") not in already_urls
            and is_recoverable_title_gap(item, query_info)
        ][:max_recover]
        if not eligible:
            return []

        try:
            timeout = max(5.0, float(os.getenv("AI_VERIFY_TIMEOUT", "25")))
            ai_results = await asyncio.wait_for(
                mgr.verify_batch(
                    images=[{"image_url": item["image_url"]} for item in eligible],
                    query=query_info.raw_query,
                    category=query_info.category or "",
                    brand=query_info.brand,
                ),
                timeout=timeout,
            )
        except Exception as e:
            logger.warning("AI recovery skipped: %s", e)
            return []

        recovered: List[ImageResult] = []
        for item, res in zip(eligible, ai_results or []):
            if res is None or getattr(res, "infra_error", False):
                continue
            if not res.is_relevant or float(res.confidence or 0.0) < 0.75:
                continue
            if getattr(res, "packaging_visible", None) is False:
                continue
            if getattr(res, "rejection_reason", None) is not None:
                continue
            if ai_verdict_contradicts_query(res, query_info):
                continue

            assessment = assess_result(item)
            is_unbranded = not bool(query_info.brand)
            recovered.append(
                ImageResult(
                    product_name=item.get("product_name") or query_info.raw_query,
                    brand=None if is_unbranded else query_info.brand,
                    category=item.get("category") or query_info.category,
                    image_url=item["image_url"],
                    thumbnail_url=item.get("thumbnail_url") or item["image_url"],
                    source=item.get("source", "Unknown Source"),
                    source_url=item.get("source_url"),
                    license=item.get("license"),
                    creator=item.get("creator"),
                    match_type="same_brand" if query_info.brand else "category_match",
                    relevance=0.78 if query_info.brand else 0.75,
                    is_unbranded=is_unbranded,
                    ai_verified=True,
                    ai_confidence=res.confidence,
                    ai_product_match=res.product_match,
                    ai_brand_match=res.brand_match,
                    ai_category_match=res.category_match,
                    ai_reasoning=res.reasoning,
                    ai_detected_variant=getattr(res, "detected_variant", None),
                    ai_detected_size=getattr(res, "detected_size", None),
                    ai_packaging_visible=getattr(res, "packaging_visible", None),
                    ai_catalogue_quality=getattr(res, "catalogue_quality", None),
                    ai_rejection_reason=None,
                    ai_verification_key=verification_identity(query_info),
                    ai_verified_at=time.time(),
                    **assessment,
                )
            )
        return recovered

    async def search(
        self,
        query: str,
        category_filter: Optional[str] = "all",
        limit: int = 5,
        unbranded_only: bool = False,
        source_filter: Optional[str] = None,
        tavily_budget: Optional[dict] = None,
        _fallback_retry: bool = False,
    ) -> SearchResponse:
        """
        Execute unified product image search using centralized provider manager.
        All providers are searched concurrently with individual timeouts.
        Optimized for speed: fails fast, skips slow validation.
        """
        query_info = process_query(query, requested_category=category_filter, unbranded=unbranded_only)
        if not query_info.normalized_query:
            return SearchResponse(
                query=query,
                original_query=query,
                detected_language=query_info.detected_language,
                translated_query=query_info.translated_query,
                brand=query_info.brand,
                category=query_info.category,
                unbranded_only=unbranded_only,
                total_results=0,
                results=[],
            )

        # Search with overall timeout. The manager appends each completed
        # provider batch to partial_results, so a late timeout does not discard
        # results that are already safe and useful.
        partial_results: List[dict] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SEARCH_TIMEOUT
        limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
        async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
            try:
                aggregated_raw = await asyncio.wait_for(
                    self.manager.search_all(
                        client=client,
                        query=query_info.raw_query,
                        query_info=query_info,
                        limit=limit,
                        unbranded_only=unbranded_only,
                        source_filter=source_filter,
                        tavily_budget=tavily_budget,
                        deadline=deadline,
                        collected=partial_results,
                        exclude_ddgs=_fallback_retry,
                    ),
                    timeout=SEARCH_TIMEOUT + SEARCH_TIMEOUT_GRACE_SECONDS,
                )
            except asyncio.TimeoutError:
                # Keep results from provider batches that already completed.
                # A batch is recorded only after it fully returns.
                logger.warning(
                    "Search timeout after %ss for %s", SEARCH_TIMEOUT, query_label(query)
                )
                log_search_event(
                    "search_timeout",
                    query=query,
                    timeout_seconds=SEARCH_TIMEOUT,
                    partial_results=len(partial_results),
                )
                aggregated_raw = list(partial_results)

        # Note: DDGS runs inside asyncio.to_thread, which cannot be cancelled
        # truly. The provider timeout bounds the wait instead.

        # Keep only results from the requested provider, when a source filter is set
        if source_filter and source_filter.strip().lower() not in ("", "all"):
            wanted = source_filter.strip().lower()
            aggregated_raw = [
                item for item in aggregated_raw
                if wanted in (item.get("source") or "").lower()
            ]

        valid_raw = [
            item for item in aggregated_raw
            if is_valid_url_syntax(item.get("image_url"))
        ]

        deduped = deduplicate_results(valid_raw)

        # Rank a few extra items so dead image links can be dropped without losing the limit
        ranked_results: List[ImageResult] = rank_and_filter_results(
            raw_results=deduped,
            query_info=query_info,
            limit=min(limit + 4, 10),
        )
        logger.info(
            "Result pipeline for %s: %d raw -> %d valid -> %d unique -> %d ranked",
            query_label(query),
            len(aggregated_raw),
            len(valid_raw),
            len(deduped),
            len(ranked_results),
        )

        # Stage 3.62C: structured, privacy-safe per-candidate rejection
        # diagnostics so "N raw -> 0 ranked" is explainable from logs alone.
        try:
            diag = diagnose_candidates(aggregated_raw, query_info)
            log_search_event(
                "candidate_screen",
                query=query,
                raw_candidates=diag["raw_candidates"],
                valid_url_candidates=diag["valid_url_candidates"],
                unique_candidates=diag["unique_candidates"],
                accepted_candidates=diag["accepted_candidates"],
                reason_counts=diag["reason_counts"],
                candidates=diag["candidates"],
            )
        except Exception:
            logger.debug("candidate diagnostics failed", exc_info=True)

        # Drop dead links and low-quality photos (hand-held shots, dark shelves).
        # Clean white-background product images are kept first.
        if ranked_results:
            display_limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
            async with httpx.AsyncClient(limits=display_limits, follow_redirects=True) as check_client:
                scores = await asyncio.gather(
                    *[
                        asyncio.wait_for(
                            score_image_quality(check_client, r.image_url),
                            timeout=DISPLAY_CHECK_TIMEOUT,
                        )
                        for r in ranked_results
                    ],
                    return_exceptions=True,
                )

            clean = []
            weak = []
            for item, score in zip(ranked_results, scores):
                if isinstance(score, Exception) or score is None or score >= WHITE_BACKGROUND_MIN:
                    clean.append(item)
                else:
                    weak.append((score, item))

            # Prefer clean white-background images. Only fall back to weak (non-dead)
            # images when there are not enough clean ones to fill the limit.
            weak.sort(key=lambda pair: pair[0], reverse=True)
            logger.info(
                "Quality filter: %d clean (white-bg) / %d weak for %s",
                len(clean),
                len(weak),
                query_label(query),
            )
            # DDGS-first display order: accepted DDGS images lead the final
            # list and other providers fill the remaining slots. The sort is
            # stable, so quality order inside each group is preserved. Dead
            # links (score <= 0) stay excluded.
            alive = clean + [item for _, item in weak if _ > 0]
            ranked_results = sorted(
                alive,
                key=lambda r: 0 if (getattr(r, "source", "") or "") == "DDGS Images" else 1,
            )[:limit]

        # Rescue path: acceptable DDGS images suppressed the fallback providers,
        # but every one of them failed the display checks (dead link, non-image
        # content, unusable aspect ratio). Retry once without DDGS so the
        # fallback providers get their chance instead of returning nothing.
        # The retry cannot loop: exclude_ddgs means no DDGS items can appear in
        # its aggregated results, so this condition cannot hold a second time.
        if (
            not _fallback_retry
            and not ranked_results
            and not source_filter
            and aggregated_raw
            and all((i.get("source") or "") == "DDGS Images" for i in aggregated_raw)
            and self.manager._acceptable_count(list(aggregated_raw), query_info) > 0
        ):
            logger.warning(
                "All acceptable DDGS images failed display checks for %s; "
                "retrying once with fallback providers only",
                query_label(query),
            )
            log_search_event(
                "fallback_retry",
                query=query,
                reason="ddgs_results_unusable",
            )
            return await self.search(
                query=query,
                category_filter=category_filter,
                limit=limit,
                unbranded_only=unbranded_only,
                source_filter=source_filter,
                tavily_budget=tavily_budget,
                _fallback_retry=True,
            )

        # Groq per-image validation removed: it is rate-limited in practice and
        # never filters (it keeps images on any error), while adding several
        # seconds of latency. Quality filtering (white background) and Tavily-first
        # ranking already keep ecommerce-usable product images.

        # Skip the sequential manager AI verification: it is slow (one call per
        # image) and non-filtering, and the parallel GroqImageValidator above
        # already handles per-image validation. Removing it keeps searches fast.

        # Optional AI vision verification (Stage 3.65 / 3.70): strictly opt-in via
        # AI_VERIFY_ON_SEARCH=true. Disabled by default; when enabled, filters out
        # AI-rejected non-product/wrong-product images and may recover genuine
        # title-gap candidates without weakening deterministic identity guards.
        await self._apply_optional_ai_verification(ranked_results, query_info)
        if os.getenv("AI_VERIFY_ON_SEARCH", "false").lower() == "true":
            reject_min_conf = float(os.getenv("AI_REJECT_MIN_CONFIDENCE", "0.60"))
            ranked_results = [
                r for r in ranked_results
                if not (
                    r.ai_verified is False
                    and (r.ai_confidence or 0.0) >= reject_min_conf
                )
            ]
            if len(ranked_results) < limit:
                max_rec = min(
                    limit - len(ranked_results),
                    max(0, int(os.getenv("AI_VERIFY_MAX_RECOVERY", "3"))),
                )
                seen_urls = {r.image_url for r in ranked_results}
                recovered = await self._recover_with_ai_verification(
                    deduped, seen_urls, query_info, max_rec
                )
                ranked_results = (ranked_results + recovered)[:limit]

        # Stage 3.75: optional Pillow secondary quality scorer & pHash dedupe
        # (feature-flagged, default OFF via QUALITY_SCORER_ENABLED=false).
        ranked_results = await apply_secondary_quality_ranking(ranked_results)

        # Detailed terminal log: which provider each returned image came from.
        source_counts: dict = {}
        for result in ranked_results:
            source_name = (getattr(result, "source", None) or "unknown").strip() or "unknown"
            source_counts[source_name] = source_counts.get(source_name, 0) + 1
        summary = ", ".join(
            f"{name}={count}"
            for name, count in sorted(source_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        ) or "none"
        logger.info(
            "Final %d image(s) for %s by provider: %s",
            len(ranked_results),
            query_label(query),
            summary,
        )
        for result in ranked_results:
            logger.info(
                "  image from %s: relevance %.2f %s",
                getattr(result, "source", None) or "unknown",
                float(getattr(result, "relevance", 0.0) or 0.0),
                getattr(result, "image_url", ""),
            )

        log_search_event(
            "search_response",
            query=query,
            language=query_info.detected_language,
            status="ok" if ranked_results else "zero_results",
            results=len(ranked_results),
            final_count=len(ranked_results),
            raw_candidate_count=len(aggregated_raw),
            limit=limit,
        )

        return SearchResponse(
            query=query_info.raw_query,
            original_query=query_info.original_query,
            detected_language=query_info.detected_language,
            translated_query=query_info.translated_query,
            brand=query_info.brand,
            category=query_info.category,
            unbranded_only=unbranded_only,
            total_results=len(ranked_results),
            results=ranked_results,
        )