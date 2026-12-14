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
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import log_search_event, query_label, sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.ddgs")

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
        logger.info(
            "DDGS Images: searching %s (max %d raw results)",
            query_label(search_query),
            max_results,
        )

        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            # Respect a minimum interval between calls.
            elapsed = time.time() - self._last_call_time
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last_call_time = time.time()

            call_start = time.perf_counter()
            try:
                results = await asyncio.wait_for(
                    asyncio.to_thread(self._search_ddgs, search_query, max_results),
                    timeout=self.timeout,
                )
                latency_ms = (time.perf_counter() - call_start) * 1000
                logger.info(
                    "DDGS Images: returned %d image(s) on attempt %d",
                    len(results), attempt,
                )
                self._emit_result_stats(
                    query, results, query_info, requested=max_results,
                    latency_ms=latency_ms, provider_success=True,
                )
                return results
            except asyncio.TimeoutError:
                latency_ms = (time.perf_counter() - call_start) * 1000
                logger.warning("DDGS Images: request timeout after %.0fs", self.timeout)
                self._emit_result_stats(
                    query, [], query_info, requested=max_results,
                    latency_ms=latency_ms, provider_success=False,
                    rejection_reason_summary="timeout",
                )
                return []
            except Exception as e:
                latency_ms = (time.perf_counter() - call_start) * 1000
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
                        sanitize_query_text(e, search_query, query),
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
                        sanitize_query_text(e, search_query, query),
                    )
                    self._emit_result_stats(
                        query, [], query_info, requested=max_results,
                        latency_ms=latency_ms, provider_success=False,
                        rejection_reason_summary=f"rate_limited:{exc_name}",
                    )
                    raise ProviderRateLimitError(
                        f"DDGS rate-limited ({exc_name})",
                        status_code=429,
                        retry_after=cooldown,
                    ) from e

                logger.warning(
                    "DDGS Images search failed (%s): %s",
                    exc_name,
                    sanitize_query_text(e, search_query, query),
                )
                self._emit_result_stats(
                    query, [], query_info, requested=max_results,
                    latency_ms=latency_ms, provider_success=False,
                    rejection_reason_summary=f"error:{exc_name}",
                )
                raise ProviderHTTPError(
                    f"DDGS failure ({exc_name}): {sanitize_query_text(e, search_query, query)}"
                ) from e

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
                    seen_urls.add(img_url)

                    title = item.get("title") or search_query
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