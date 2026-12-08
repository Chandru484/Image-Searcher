import os
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import ProcessedQuery


class OpenverseProvider(BaseImageProvider):
    """
    Openverse API Provider.
    Optional fallback provider. If api.openverse.org is unreachable or requires
    registration, this provider safely returns an empty list without interrupting
    Open Food Facts, Wikimedia Commons, Open Beauty Facts, or Open Products Facts.
    NO API KEY IS REQUIRED for the application to work.
    """
    name = "Openverse"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 3.0):
        ua = user_agent or os.getenv(
            "OPENVERSE_USER_AGENT",
            "StoreImageFinder/1.0 (contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        self.api_url = "https://api.openverse.org/v1/images/"
        self.api_key = os.getenv("OPENVERSE_API_KEY", "")

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        return True

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        params = {
            "q": query,
            "page_size": min(limit * 2, 8),
        }
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            response = await client.get(
                self.api_url,
                params=params,
                headers=headers,
                timeout=self.timeout,
            )
            if response.status_code != 200:
                return []

            data = response.json()
            items = data.get("results", [])
            results: List[dict] = []

            for item in items:
                img_url = item.get("url")
                if not img_url:
                    continue

                thumb_url = item.get("thumbnail") or img_url
                title = item.get("title") or query_info.raw_query.title()
                license_str = item.get("license", "").upper()
                license_ver = item.get("license_version", "")
                full_license = f"Creative Commons {license_str} {license_ver}".strip() if license_str else "Creative Commons"

                results.append(
                    {
                        "product_name": title[:60] if len(title) > 60 else title,
                        "brand": None,
                        "category": query_info.category,
                        "image_url": img_url,
                        "thumbnail_url": thumb_url,
                        "source": self.name,
                        "source_url": item.get("foreign_landing_url"),
                        "license": full_license,
                        "creator": item.get("creator"),
                        "is_unbranded": True,
                    }
                )
                if len(results) >= limit:
                    break

            return results

        except Exception:
            # If Openverse is blocked, rate-limited, or unreachable, return empty list gracefully
            return []
