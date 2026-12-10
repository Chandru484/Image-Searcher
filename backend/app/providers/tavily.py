import asyncio
import logging
import os
import re
from typing import List, Optional

import httpx

from app.providers.base import BaseImageProvider
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.tavily")


class TavilyImageProvider(BaseImageProvider):
    """
    Tavily Search API provider.
    Uses the tavily-python SDK (search_depth="basic", 1 credit per call) to fetch
    product image URLs. If TAVILY_API_KEY fails, retries once with
    TAVILY_API_KEY_FALLBACK when it is set. Returns an empty list gracefully
    when the key is missing, the request times out, the rate limit is hit, or
    no images are found, so the other providers continue to work.
    """

    name = "Tavily Images"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 10.0):
        super().__init__(user_agent=user_agent, timeout=timeout)
        self._refresh_config()

    def _refresh_config(self):
        """Refresh configuration from environment variables."""
        self.api_key = os.getenv("TAVILY_API_KEY", "").strip()
        self.fallback_api_key = os.getenv("TAVILY_API_KEY_FALLBACK", "").strip()

    @property
    def is_configured(self) -> bool:
        """True if a primary or fallback Tavily API key is present."""
        self._refresh_config()
        return bool(self.api_key or self.fallback_api_key)

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        """Tavily image search supports every category and product type."""
        return True

    def _search_sync(self, api_key: str, search_query: str, limit: int) -> dict:
        """Run the blocking Tavily SDK call. Runs in a worker thread."""
        try:
            from tavily import TavilyClient
        except ImportError as e:
            raise RuntimeError(
                "tavily-python is not installed. Run: pip install tavily-python"
            ) from e

        client = TavilyClient(api_key=api_key)
        return client.search(
            query=search_query,
            search_depth="basic",
            include_images=True,
            include_favicon=True,
            max_results=max(1, min(limit, 10)),
        )

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        if not self.is_configured:
            logger.warning("Tavily Search: TAVILY_API_KEY is not set")
            return []

        # Build more targeted search query for food/departmental store items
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

        api_keys = []
        for key in (self.api_key, self.fallback_api_key):
            if key and key not in api_keys:
                api_keys.append(key)

        data = None
        for index, api_key in enumerate(api_keys):
            label = "primary" if index == 0 else "fallback"
            try:
                data = await self._call_tavily(api_key, search_query, limit)
                break
            except asyncio.TimeoutError:
                logger.warning("Tavily Search (%s key): Request timeout", label)
            except Exception as e:
                logger.warning(
                    "Tavily Search (%s key) failed: %s",
                    label,
                    sanitize_query_text(e, search_query),
                )

        if not data:
            return []

        return self._parse_response(data, query_info, limit)

    async def _call_tavily(
        self, api_key: str, search_query: str, limit: int
    ) -> dict:
        """Run the blocking SDK call in a thread when an event loop is running."""
        try:
            asyncio.get_running_loop()
            has_loop = True
        except RuntimeError:
            has_loop = False

        if not has_loop:
            return self._search_sync(api_key, search_query, limit)

        return await asyncio.wait_for(
            asyncio.to_thread(self._search_sync, api_key, search_query, limit),
            timeout=self.timeout,
        )

    def _parse_response(
        self, data: dict, query_info: ProcessedQuery, limit: int
    ) -> List[dict]:
        """Normalize a Tavily response into the provider result schema."""
        images = data.get("images") or []
        if not images:
            logger.info("Tavily Search: No images in response")
            return []

        results_page = data.get("results") or []
        first_result = results_page[0] if results_page else {}
        source_url = first_result.get("url")
        source_title = first_result.get("title") or ""
        display_link = "tavily"

        is_unbranded = (
            query_info.unbranded_only
            or (not query_info.brand and query_info.is_generic_query)
        )

        default_title = query_info.raw_query.title()
        clean_title = re.sub(r"[\r\n\t]+", " ", source_title).strip() or default_title
        if len(clean_title) > 60:
            clean_title = clean_title[:60].rsplit(" ", 1)[0]

        results: List[dict] = []
        seen = set()

        for item in images:
            if isinstance(item, str):
                img_url = item.strip()
                thumb_url = img_url
            elif isinstance(item, dict):
                img_url = (item.get("url") or "").strip()
                thumb_url = (item.get("thumbnail_url") or img_url).strip()
            else:
                continue

            if not img_url or img_url in seen:
                continue
            seen.add(img_url)

            results.append(
                {
                    "product_name": clean_title,
                    "brand": None if is_unbranded else query_info.brand,
                    "category": query_info.category,
                    "image_url": img_url,
                    "thumbnail_url": thumb_url or img_url,
                    "source": f"Tavily Images ({display_link})",
                    "source_url": source_url,
                    "license": "Tavily Search (Check site for usage rights)",
                    "creator": display_link,
                    "is_unbranded": is_unbranded,
                }
            )

            if len(results) >= limit:
                break

        return results
