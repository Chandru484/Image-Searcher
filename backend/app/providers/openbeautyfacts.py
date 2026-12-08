import os
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import CATEGORY_PERSONAL_CARE, ProcessedQuery


class OpenBeautyFactsProvider(BaseImageProvider):
    name = "Open Beauty Facts"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 6.0):
        ua = user_agent or os.getenv(
            "OPENBEAUTYFACTS_USER_AGENT",
            "StoreImageFinder/1.0 (contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        self.base_url = "https://world.openbeautyfacts.org/cgi/search.pl"

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        if is_fresh_produce:
            return False
        return category in (CATEGORY_PERSONAL_CARE, "all", "Other")

    async def _fetch(self, client: httpx.AsyncClient, search_term: str, limit: int) -> List[dict]:
        params = {
            "search_terms": search_term,
            "search_simple": 1,
            "action": "process",
            "json": 1,
            "page_size": min(limit * 3, 15),
            "fields": "code,product_name,product_name_en,brands,image_url,image_front_url,image_front_small_url,image_small_url,categories,url,creator",
        }
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        response = await client.get(
            self.base_url,
            params=params,
            headers=headers,
            timeout=self.timeout,
        )
        if response.status_code != 200:
            return []

        data = response.json()
        return data.get("products", [])

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        try:
            products = await self._fetch(client, query, limit)

            # If no products found, try normalized query (e.g. 'close up paste')
            if not products and query_info.normalized_query and query_info.normalized_query != query.lower():
                products = await self._fetch(client, query_info.normalized_query, limit)

            # If no products found and we have a detected brand (e.g. 'Close Up' or 'Dove'), fallback to brand search
            if not products and query_info.brand and query_info.brand.lower() != query.lower():
                products = await self._fetch(client, query_info.brand, limit)

            results: List[dict] = []
            for prod in products:
                img_url = prod.get("image_front_url") or prod.get("image_url")
                if not img_url:
                    continue

                thumb_url = (
                    prod.get("image_front_small_url")
                    or prod.get("image_small_url")
                    or img_url
                )

                prod_name = (
                    prod.get("product_name")
                    or prod.get("product_name_en")
                    or query
                )

                raw_brands = prod.get("brands", "")
                brand = raw_brands.split(",")[0].strip() if raw_brands else query_info.brand
                if not brand and query_info.brand:
                    brand = query_info.brand

                code = prod.get("code", "")
                source_url = prod.get("url") or (f"https://world.openbeautyfacts.org/product/{code}" if code else None)

                results.append(
                    {
                        "product_name": prod_name,
                        "brand": brand if brand else None,
                        "category": CATEGORY_PERSONAL_CARE,
                        "image_url": img_url,
                        "thumbnail_url": thumb_url,
                        "source": self.name,
                        "source_url": source_url,
                        "license": "ODbL / CC BY-SA 3.0 (Open Beauty Facts contributors)",
                        "creator": prod.get("creator"),
                        "is_unbranded": False,
                    }
                )
                if len(results) >= limit:
                    break

            return results

        except Exception:
            return []
