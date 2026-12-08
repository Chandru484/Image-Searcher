import os
import re
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import CATEGORY_FRUITS_VEGETABLES, ProcessedQuery


COMMODITY_ALIASES = {
    "soap": "bar of soap",
    "salt": "table salt",
    "atta": "wheat flour",
    "flour": "wheat flour",
    "rice": "rice grains",
    "milk": "milk bottle",
    "sugar": "sugar crystals",
    "oil": "cooking oil",
    "tea": "tea leaves",
    "coffee": "coffee beans",
    "egg": "chicken eggs",
    "eggs": "chicken eggs",
    "butter": "butter block",
    "ghee": "clarified butter",
    "dal": "lentils",
    "pulses": "lentils",
    "apple": "red apple",
    "banana": "ripe banana",
    "tomato": "fresh tomato",
    "potato": "potatoes",
    "onion": "red onion",
}


def strip_html(text: Optional[str]) -> Optional[str]:
    """Strip HTML tags from metadata strings."""
    if not text:
        return None
    clean = re.sub(r"<[^>]+>", "", text).strip()
    return clean if clean else None


class WikimediaCommonsProvider(BaseImageProvider):
    name = "Wikimedia Commons"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 6.0):
        ua = user_agent or os.getenv(
            "WIKIMEDIA_USER_AGENT",
            "StoreImageFinder/1.0 (https://github.com/storeimagefinder; contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        self.api_url = "https://commons.wikimedia.org/w/api.php"

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        if is_fresh_produce:
            return True
        return category in (CATEGORY_FRUITS_VEGETABLES, "all", "Other", "Packaged Groceries")

    async def _fetch_pages(self, client: httpx.AsyncClient, search_query: str, limit: int) -> dict:
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": search_query,
            "gsrnamespace": "6",  # Namespace 6 = File:
            "gsrlimit": min(limit * 3, 15),
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata|mime",
            "iiurlwidth": "640",
            "format": "json",
        }
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        response = await client.get(
            self.api_url,
            params=params,
            headers=headers,
            timeout=self.timeout,
        )
        if response.status_code != 200:
            return {}

        data = response.json()
        return data.get("query", {}).get("pages", {})

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        try:
            # Determine best search term: for unbranded search, use cleaned terms or commodity alias
            search_term = query_info.cleaned_terms if (query_info.unbranded_only and query_info.cleaned_terms) else query
            alias = COMMODITY_ALIASES.get(search_term.strip().lower())

            # Try specific bitmap search, then alias or broader search if needed
            pages = await self._fetch_pages(client, f"filetype:bitmap {search_term}", limit)
            if (not pages or len(pages) < 2) and alias:
                alias_pages = await self._fetch_pages(client, f"filetype:bitmap {alias}", limit)
                pages.update(alias_pages)

            if not pages:
                pages = await self._fetch_pages(client, search_term, limit)

            results: List[dict] = []
            for page_id, page in pages.items():
                imageinfo_list = page.get("imageinfo", [])
                if not imageinfo_list:
                    continue

                info = imageinfo_list[0]
                img_url = info.get("url")
                if not img_url:
                    continue

                thumb_url = info.get("thumburl") or img_url
                mime = info.get("mime", "").lower()

                if "pdf" in mime or "tiff" in mime:
                    continue

                extmeta = info.get("extmetadata", {})
                raw_title = page.get("title", "")
                clean_title = re.sub(r"^File:", "", raw_title, flags=re.IGNORECASE)
                clean_title = re.sub(r"\.[a-zA-Z0-9]{3,4}$", "", clean_title).replace("_", " ").strip()

                artist = strip_html(extmeta.get("Artist", {}).get("value"))
                license_name = (
                    extmeta.get("LicenseShortName", {}).get("value")
                    or extmeta.get("UsageTerms", {}).get("value")
                    or "Creative Commons / Public Domain"
                )
                source_page = info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{raw_title.replace(' ', '_')}"

                category = CATEGORY_FRUITS_VEGETABLES if query_info.is_fresh_produce else query_info.category

                results.append(
                    {
                        "product_name": clean_title if len(clean_title) <= 50 else query_info.raw_query.title(),
                        "brand": None,
                        "category": category,
                        "image_url": img_url,
                        "thumbnail_url": thumb_url,
                        "source": self.name,
                        "source_url": source_page,
                        "license": license_name,
                        "creator": artist,
                        "is_unbranded": True,
                    }
                )
                if len(results) >= limit:
                    break

            return results

        except Exception:
            return []
