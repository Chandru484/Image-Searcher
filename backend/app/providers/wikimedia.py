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
    "shampoo": "shampoo bottle",
    "toothpaste": "toothpaste tube",
    "bread": "bread loaf",
    "cheese": "cheese block",
    "yogurt": "yogurt cup",
    "butter": "butter block",
}

PACKAGED_ALIASES = {
    "milk": "milk carton packaging",
    "rice": "rice bag packaging",
    "oil": "cooking oil bottle",
    "atta": "flour bag packaging",
    "salt": "salt packet",
    "sugar": "sugar bag",
    "tea": "tea box packaging",
    "coffee": "coffee jar",
    "bread": "bread packaging",
    "cheese": "cheese packaging",
    "yogurt": "yogurt cup packaging",
    "biscuit": "biscuit packet",
    "biscuits": "biscuit packet",
    "chips": "chips packet",
    "snack": "snack packaging",
    "noodles": "noodles packet",
    "pasta": "pasta box",
    "juice": "juice carton",
    "water": "water bottle",
}


def strip_html(text: Optional[str]) -> Optional[str]:
    """Strip HTML tags from metadata strings."""
    if not text:
        return None
    clean = re.sub(r"<[^>]+>", "", text).strip()
    return clean if clean else None


class WikimediaCommonsProvider(BaseImageProvider):
    name = "Wikimedia Commons"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 10.0):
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
            "gsrnamespace": "6",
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

    def _build_search_queries(self, query: str, query_info: ProcessedQuery) -> List[str]:
        """Build optimized search queries for different product types."""
        queries = []
        base = query_info.cleaned_terms if query_info.cleaned_terms else query
        base_lower = base.strip().lower()

        if query_info.unbranded_only or query_info.is_fresh_produce:
            alias = COMMODITY_ALIASES.get(base_lower)
            if alias:
                queries.append(alias)
            queries.append(base)
            queries.append(f"{base} isolated")
            queries.append(f"{base} white background")
            queries.append(f"{base} food product")
        elif query_info.brand:
            brand = query_info.brand.strip()
            queries.append(f"{brand} {base} packaging")
            queries.append(f"{brand} {base} product")
            if base_lower in PACKAGED_ALIASES:
                queries.append(f"{brand} {PACKAGED_ALIASES[base_lower]}")
            queries.append(f"{brand} {base}")
            queries.append(f"{brand} {base} grocery")
        else:
            alias = PACKAGED_ALIASES.get(base_lower)
            if alias:
                queries.append(alias)
            queries.append(f"{base} packaging")
            queries.append(f"{base} product")
            queries.append(f"{base} food product")
            queries.append(f"{base} grocery")
            queries.append(base)

        return queries

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        try:
            search_queries = self._build_search_queries(query, query_info)
            all_pages = {}

            for sq in search_queries:
                if len(all_pages) >= limit * 2:
                    break
                pages = await self._fetch_pages(client, sq, limit)
                all_pages.update(pages)

            results: List[dict] = []
            for page_id, page in all_pages.items():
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
                        "product_name": clean_title if len(clean_title) <= 60 else query_info.raw_query.title(),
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