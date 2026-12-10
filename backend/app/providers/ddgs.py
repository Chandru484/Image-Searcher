import asyncio
import logging
import os
import random
import time
from typing import List, Optional

import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import query_label, sanitize_query_text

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

            try:
                results = await asyncio.wait_for(
                    asyncio.to_thread(self._search_ddgs, search_query, max_results),
                    timeout=self.timeout,
                )
                logger.info(
                    "DDGS Images: returned %d image(s) on attempt %d",
                    len(results), attempt,
                )
                return results
            except asyncio.TimeoutError:
                logger.warning("DDGS Images: request timeout after %.0fs", self.timeout)
                return []
            except Exception as e:
                is_rate_limit = "ratelimit" in type(e).__name__.lower() or "rate" in str(e).lower()
                if attempt >= max_attempts or not is_rate_limit:
                    logger.warning(
                        "DDGS Images search failed: %s",
                        sanitize_query_text(e, search_query, query),
                    )
                    return []
                logger.warning(
                    "DDGS Images: attempt %d failed (%s), retrying",
                    attempt,
                    sanitize_query_text(e, search_query, query),
                )
                backoff = min(8.0, (2 ** (attempt - 1)) + random.uniform(0, 1))
                await asyncio.sleep(backoff)

        return []

    def _search_ddgs(self, search_query: str, max_results: int) -> List[dict]:
        """Blocking DDGS image search call."""

        self._rate_limit()

        results: List[dict] = []
        seen_urls = set()

        try:
            with DDGS(timeout=10) as ddgs:
                for item in ddgs.images(search_query, max_results=max_results):
                    img_url = item.get("image") or item.get("thumbnail")
                    if not img_url or img_url in seen_urls:
                        continue
                    seen_urls.add(img_url)

                    title = item.get("title") or search_query
                    source_url = item.get("url")

                    results.append({
                        "product_name": title[:60] if len(title) > 60 else title,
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

        except Exception as e:
            logger.warning("DDGS search error: %s", sanitize_query_text(e, search_query))

        return results