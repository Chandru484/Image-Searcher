import asyncio
import logging
import os
import random
import time
from typing import List, Optional

import httpx
from app.providers.base import (
    BaseImageProvider,
    ProviderHTTPError,
    ProviderRateLimitError,
)
from app.services.image_ranker import calculate_relevance, is_relevant_score
from app.services.image_validator import is_valid_url_syntax
from app.services.query_processor import (
    ProcessedQuery,
    build_provider_query,
    normalize_text,
)
from app.services.telemetry import log_search_event, query_label, sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.ddgs")


class _VariantTimeout(Exception):
    """Internal signal: one query variant exceeded its call budget."""

# Check if ddgs is available
try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False
    logger.warning("ddgs library not installed. DDGS Images provider will be disabled.")


class DDGSImageProvider(BaseImageProvider):
    """
    DuckDuckGo Images search provider using ddgs library.
    Free, no API key required, unlimited searches.
    Used as fallback before Tavily to save Tavily credits.
    """

    name = "DDGS Images"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 15.0):
        super().__init__(user_agent=user_agent, timeout=timeout)
        self._last_call_time: float = 0
        self._min_interval = float(os.getenv("DDGS_MIN_INTERVAL", "1.5"))
        # DDG image SERPs are egress-IP personalized; the region param ('l')
        # is a cheap ops lever for regional tuning (default unchanged).
        self._region = os.getenv("DDGS_REGION", "us-en").strip() or "us-en"
        # Stage 3.73: ddgs 'auto' mode runs only ONE images engine per call
        # (both engines share provider="bing" and are deduplicated, winner
        # picked at random). Try explicit backends in order so one engine's
        # block/timeout cannot sink the other.
        self._backends = [
            b.strip()
            for b in os.getenv("DDGS_BACKENDS", "auto,bing,duckduckgo").split(",")
            if b.strip()
        ] or ["auto"]
        self._ddgs_timeout = float(os.getenv("DDGS_TIMEOUT", "10"))

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        """DDGS supports every category and product type."""
        return True

    @property
    def is_available(self) -> bool:
        """Check if ddgs library is available."""
        return DDGS_AVAILABLE

    def _rate_limit(self):
        """Enforce minimum interval between calls to avoid rate limiting (non-blocking)."""
        elapsed = time.time() - self._last_call_time
        if elapsed < self._min_interval:
            # Don't block - just return, the search will run anyway
            pass
        self._last_call_time = time.time()

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        """
        Search DDGS for images with bounded retries and rate limiting.
        """
        if not self.is_available:
            logger.debug("DDGS Images: ddgs library not available, skipping")
            return []

        # Build targeted search query for product images
        if query_info.unbranded_only and query_info.cleaned_terms:
            search_query = f"{query_info.cleaned_terms} product photo isolated white background"
        elif query_info.is_fresh_produce:
            search_query = f"{query} fresh produce white background photo"
        elif query_info.brand:
            search_query = build_provider_query(
                query, query_info, "official product image white background"
            )
        else:
            search_query = f"{query} official product packshot white background"

        max_results = min(limit * 2, 10)
        variants = self._query_variants(search_query, query_info, query)
        logger.info(
            "DDGS Images: searching %s (+%d variant(s), max %d raw results)",
            query_label(search_query),
            max(0, len(variants) - 1),
            max_results,
        )

        # Multi-query rescue: image SERPs are volatile run-to-run, so when the
        # first formulation returns nothing acceptable a small number of
        # carefully-scoped variants gets additional SERP draws. The loop stops
        # early once enough acceptable candidates exist or the time budget is
        # spent; the outer manager timeout still bounds the whole provider.
        budget = float(os.getenv("DDGS_QUERY_BUDGET_SECONDS", "7"))
        target = min(limit, 6)
        t0 = time.perf_counter()
        pool: List[dict] = []
        seen_urls = set()
        last_error: Optional[Exception] = None
        last_error_kind = ""
        timed_out = False
        latency_ms = 0.0

        for idx, variant in enumerate(variants):
            if idx > 0:
                elapsed = time.perf_counter() - t0
                acceptable = self._pool_acceptable(pool, query_info)
                if elapsed > budget or acceptable >= target:
                    logger.info(
                        "DDGS Images: stopping variants for %s "
                        "(elapsed=%.1fs, acceptable=%d, target=%d)",
                        query_label(query), elapsed, acceptable, target,
                    )
                    break
            # Never start a variant that cannot finish inside the budget.
            remaining = budget - (time.perf_counter() - t0)
            call_timeout = min(self.timeout, max(2.0, remaining))
            try:
                results = await self._search_with_retries(
                    variant, max_results, call_timeout
                )
            except _VariantTimeout:
                timed_out = True
                latency_ms = (time.perf_counter() - t0) * 1000
                logger.warning(
                    "DDGS Images: variant %d/%d timed out after %.1fs",
                    idx + 1, len(variants), call_timeout,
                )
                break
            except ProviderRateLimitError as e:
                latency_ms = (time.perf_counter() - t0) * 1000
                self._emit_result_stats(
                    query, pool, query_info, requested=max_results,
                    latency_ms=latency_ms, provider_success=False,
                    rejection_reason_summary="rate_limited",
                )
                raise e
            except ProviderHTTPError as e:
                last_error = e
                last_error_kind = getattr(e, "ddgs_exc_name", type(e).__name__)
                logger.info(
                    "DDGS Images: variant %d/%d failed (%s); trying next",
                    idx + 1, len(variants), last_error_kind,
                )
                continue

            added = 0
            for item in results:
                img_url = item.get("image_url")
                if not img_url or img_url in seen_urls:
                    continue
                seen_urls.add(img_url)
                pool.append(item)
                added += 1
            latency_ms = (time.perf_counter() - t0) * 1000
            logger.info(
                "DDGS Images: variant %d/%d returned %d image(s) (+%d new)",
                idx + 1, len(variants), len(results), added,
            )

        if not pool:
            if timed_out:
                reason = "timeout"
            elif last_error is not None:
                reason = f"error:{last_error_kind}"
            else:
                reason = ""
            self._emit_result_stats(
                query, [], query_info, requested=max_results,
                latency_ms=latency_ms,
                provider_success=not timed_out and last_error is None,
                rejection_reason_summary=reason,
            )
            if last_error is not None:
                raise last_error
            return []

        # When the merged pool exceeds the cap, keep acceptable candidates
        # first (stable: SERP order is preserved inside each group).
        final = pool
        if len(pool) > max_results:
            acceptable_flags = [
                self._is_acceptable(item, query_info) for item in pool
            ]
            order = sorted(
                range(len(pool)),
                key=lambda i: 0 if acceptable_flags[i] else 1,
            )
            final = [pool[i] for i in order[:max_results]]

        self._emit_result_stats(
            query, final, query_info, requested=max_results,
            latency_ms=latency_ms, provider_success=True,
        )
        return final

    def _query_variants(
        self,
        search_query: str,
        query_info: ProcessedQuery,
        query: str,
    ) -> List[str]:
        """Ordered, deduplicated DDGS query strings for one product search.

        The first entry is always the production formulation. Later entries
        only re-scope the SAME product identity — the plain normalized query,
        or brand + product terms + "packshot" — never broader terms that could
        introduce unrelated meanings. No sizes or variants are fabricated.
        """
        variants = [search_query]
        plain = normalize_text(query_info.normalized_query or query)
        if plain:
            variants.append(plain)
        brand = normalize_text(query_info.brand or "")
        terms = normalize_text(query_info.cleaned_terms or "")
        if brand and terms:
            variants.append(f"{brand} {terms} packshot")
        elif terms:
            variants.append(f"{terms} product photo")

        seen = set()
        unique: List[str] = []
        for value in variants:
            value = " ".join((value or "").split())
            key = value.lower()
            if value and key not in seen:
                seen.add(key)
                unique.append(value)
        try:
            max_variants = max(1, int(os.getenv("DDGS_MAX_QUERY_VARIANTS", "3")))
        except (TypeError, ValueError):
            max_variants = 3
        return unique[:max_variants]

    @staticmethod
    def _is_acceptable(item: dict, query_info: ProcessedQuery) -> bool:
        """Same contract the manager uses: relevant score + valid URL."""
        if not is_valid_url_syntax(item.get("image_url")):
            return False
        try:
            score, _ = calculate_relevance(item, query_info)
        except Exception:
            score = 0.0
        return is_relevant_score(score)

    @classmethod
    def _pool_acceptable(cls, pool: List[dict], query_info: ProcessedQuery) -> int:
        return sum(1 for item in pool if cls._is_acceptable(item, query_info))

    async def _search_with_retries(
        self,
        variant: str,
        max_results: int,
        call_timeout: float,
    ) -> List[dict]:
        """One query variant with bounded rate-limit retries."""
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            # Respect a minimum interval between calls.
            elapsed = time.time() - self._last_call_time
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last_call_time = time.time()

            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(self._search_ddgs, variant, max_results),
                    timeout=call_timeout,
                )
            except asyncio.TimeoutError:
                raise _VariantTimeout()
            except Exception as e:
                exc_name = type(e).__name__
                exc_msg = str(e).lower()
                is_rate_limit = (
                    "ratelimit" in exc_name.lower()
                    or "rate" in exc_msg
                    or "429" in exc_msg
                    or "403" in exc_msg
                    or "access denied" in exc_msg
                )
                if is_rate_limit and attempt < max_attempts:
                    logger.warning(
                        "DDGS Images: attempt %d/%d rate-limited (%s: %s), retrying",
                        attempt,
                        max_attempts,
                        exc_name,
                        sanitize_query_text(e, variant),
                    )
                    backoff = min(8.0, (2 ** (attempt - 1)) + random.uniform(0, 1))
                    await asyncio.sleep(backoff)
                    continue

                if is_rate_limit:
                    cooldown = float(os.getenv("DDGS_COOLDOWN_SECONDS", "60"))
                    logger.warning(
                        "DDGS Images rate-limited after %d attempt(s) (%s): %s",
                        attempt,
                        exc_name,
                        sanitize_query_text(e, variant),
                    )
                    raise ProviderRateLimitError(
                        f"DDGS rate-limited ({exc_name})",
                        status_code=429,
                        retry_after=cooldown,
                    ) from e

                logger.warning(
                    "DDGS Images search failed (%s): %s",
                    exc_name,
                    sanitize_query_text(e, variant),
                )
                err = ProviderHTTPError(
                    f"DDGS failure ({exc_name}): "
                    f"{sanitize_query_text(e, variant)}"
                )
                err.ddgs_exc_name = exc_name
                raise err from e

        return []

    @staticmethod
    def _emit_result_stats(
        query: str,
        results: List[dict],
        query_info: ProcessedQuery,
        requested: int,
        latency_ms: float,
        provider_success: bool,
        rejection_reason_summary: str = "",
    ) -> None:
        """Emit structured raw/filtered counts for DDGS image results.

        Counts use the same relevance contract as the final pipeline so
        Render-vs-local SERP differences are directly comparable. Never logs
        keys, secrets, or full result payloads.
        """
        try:
            raw = len(results)
            valid = 0
            relevant = 0
            for item in results:
                if is_valid_url_syntax(item.get("image_url")):
                    valid += 1
                try:
                    score, _ = calculate_relevance(item, query_info)
                except Exception:
                    score = 0.0
                if is_relevant_score(score):
                    relevant += 1
            log_search_event(
                "ddgs_image_results",
                query=query,
                requested_count=requested,
                raw_result_count=raw,
                valid_image_count=valid,
                relevant_image_count=relevant,
                rejected_image_count=raw - relevant,
                latency_ms=round(latency_ms, 1),
                provider_success=provider_success,
                rejection_reason_summary=rejection_reason_summary,
            )
        except Exception:
            # Telemetry must never break a search.
            pass

    def _search_ddgs(self, search_query: str, max_results: int) -> List[dict]:
        """Blocking DDGS image search call."""

        self._rate_limit()

        results: List[dict] = []
        seen_urls = set()

        last_err: Optional[Exception] = None
        with DDGS(timeout=self._ddgs_timeout) as ddgs:
            for backend in self._backends:
                items: List[dict] = []
                try:
                    for item in ddgs.images(
                        search_query,
                        max_results=max_results,
                        region=self._region,
                        backend=backend,
                    ):
                        items.append(item)
                except Exception as e:
                    # Engine-level failure (block, timeout, rate limit, empty
                    # SERP): try the next configured backend before giving up.
                    last_err = e
                    logger.info(
                        "DDGS Images: backend %s failed (%s); trying next",
                        backend, type(e).__name__,
                    )
                    continue
                for item in items:
                    img_url = item.get("image") or item.get("thumbnail")
                    if not img_url or img_url in seen_urls:
                        continue
                    # A missing title must never fall back to the search query:
                    # that would fabricate product-name evidence and let any
                    # image pass relevance as an "exact product" match.
                    title = (item.get("title") or "").strip()
                    if not title:
                        continue
                    seen_urls.add(img_url)
                    source_url = item.get("url")

                    results.append({
                        "product_name": title[:160] if len(title) > 160 else title,
                        "brand": None,
                        "category": "General",
                        "image_url": img_url,
                        "thumbnail_url": img_url,
                        "source": self.name,
                        "source_url": source_url,
                        "license": "DuckDuckGo Images (Check site for usage rights)",
                        "creator": "DDGS",
                        "is_unbranded": True,
                    })

                    if len(results) >= max_results:
                        break
                if results:
                    return results

        if last_err is not None:
            raise last_err
        return results