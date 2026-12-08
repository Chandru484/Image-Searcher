import logging
import os
import re
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import ProcessedQuery

logger = logging.getLogger("store_image_finder.providers.google")


class GoogleImageProvider(BaseImageProvider):
    """
    Google Custom Search JSON API Provider.
    Queries Google Images using official API keys (GOOGLE_API_KEY & GOOGLE_SEARCH_ENGINE_ID).
    Google provides 100 free requests per day.
    If keys are not configured or quota is exceeded, returns empty list gracefully
    so open repositories continue working seamlessly.
    """
    name = "Google Images"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 5.0):
        super().__init__(user_agent=user_agent, timeout=timeout)
        self.api_url = "https://www.googleapis.com/customsearch/v1"
        self.api_key = os.getenv("GOOGLE_API_KEY", "").strip()
        self.cse_id = os.getenv("GOOGLE_SEARCH_ENGINE_ID", os.getenv("GOOGLE_CSE_ID", "")).strip()

    @property
    def is_configured(self) -> bool:
        """True if both API key and Search Engine ID are present."""
        return bool(self.api_key and self.cse_id)

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        """Google Images supports every category and product type."""
        return True

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        # Refresh env in case .env was loaded or modified at runtime
        api_key = self.api_key or os.getenv("GOOGLE_API_KEY", "").strip()
        cse_id = self.cse_id or os.getenv("GOOGLE_SEARCH_ENGINE_ID", os.getenv("GOOGLE_CSE_ID", "")).strip()

        if not api_key or not cse_id:
            # Standby mode: keys not yet configured
            return []

        search_query = query
        if query_info.unbranded_only and query_info.cleaned_terms:
            search_query = f"{query_info.cleaned_terms} product photo"

        params = {
            "key": api_key,
            "cx": cse_id,
            "q": search_query,
            "searchType": "image",
            "imgType": "photo",
            "safe": "active",
            "num": min(limit * 2, 10),
        }

        try:
            response = await client.get(
                self.api_url,
                params=params,
                timeout=self.timeout,
            )

            if response.status_code == 403:
                data = response.json()
                reason = data.get("error", {}).get("message", "Quota exceeded or invalid key")
                logger.warning(f"Google Image API 403: {reason}")
                return []

            if response.status_code != 200:
                logger.warning(f"Google Image API HTTP {response.status_code}")
                return []

            data = response.json()
            items = data.get("items", [])
            results: List[dict] = []

            for item in items:
                img_url = item.get("link")
                if not img_url:
                    continue

                img_info = item.get("image", {})
                thumb_url = img_info.get("thumbnailLink") or img_url
                raw_title = item.get("title", "")
                display_link = item.get("displayLink", "Web")
                context_link = img_info.get("contextLink") or img_url

                # Clean title
                clean_title = re.sub(r"[\r\n\t]+", " ", raw_title).strip()
                if len(clean_title) > 60:
                    clean_title = clean_title[:60].rsplit(" ", 1)[0]

                # Determine if unbranded
                is_unbranded = (
                    query_info.unbranded_only
                    or (not query_info.brand and query_info.is_generic_query)
                )

                results.append(
                    {
                        "product_name": clean_title or query_info.raw_query.title(),
                        "brand": None if is_unbranded else query_info.brand,
                        "category": query_info.category,
                        "image_url": img_url,
                        "thumbnail_url": thumb_url,
                        "source": f"Google Images ({display_link})",
                        "source_url": context_link,
                        "license": "Google Custom Search (Check site for usage rights)",
                        "creator": display_link,
                        "is_unbranded": is_unbranded,
                    }
                )

                if len(results) >= limit:
                    break

            return results

        except Exception as e:
            logger.warning(f"Google Image Search failed: {e}")
            return []
