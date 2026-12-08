import asyncio
import os
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import (
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_PACKAGED_GROCERIES,
    ProcessedQuery,
)


class OpenFoodFactsProvider(BaseImageProvider):
    name = "Open Food Facts"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 6.0):
        ua = user_agent or os.getenv(
            "OPENFOODFACTS_USER_AGENT",
            "StoreImageFinder/1.0 (contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        # Dedicated India endpoint for Tamil Nadu & Indian FMCG priority
        self.india_url = "https://in.openfoodfacts.org/cgi/search.pl"
        self.world_url = "https://world.openfoodfacts.org/cgi/search.pl"

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        if is_fresh_produce:
            return False
        return category in (CATEGORY_PACKAGED_GROCERIES, CATEGORY_BEVERAGES_SNACKS, "all", "Other")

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

        # Try India endpoint first for Tamil Nadu products, fallback to World endpoint
        for base_url in [self.india_url, self.world_url]:
            for attempt in range(2):
                try:
                    response = await client.get(
                        base_url,
                        params=params,
                        headers=headers,
                        timeout=self.timeout,
                    )
                    if response.status_code == 200:
                        data = response.json()
                        products = data.get("products", [])
                        if products:
                            return products
                    elif response.status_code in (500, 502, 503, 504):
                        await asyncio.sleep(0.4)
                        continue
                except Exception:
                    if attempt == 0:
                        await asyncio.sleep(0.3)
                        continue
        return []

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        try:
            products = await self._fetch(client, query, limit)

            # Try normalized query (with space-separated glued words like 'milk bikis')
            if not products and query_info.normalized_query and query_info.normalized_query != query.lower():
                products = await self._fetch(client, query_info.normalized_query, limit)

            # Try cleaned terms
            if not products and query_info.cleaned_terms and query_info.cleaned_terms != query.lower():
                products = await self._fetch(client, query_info.cleaned_terms, limit)

            # Try brand fallback
            if not products and query_info.brand and query_info.brand.lower() != query.lower():
                products = await self._fetch(client, query_info.brand, limit)

            results: List[dict] = []
            for prod in products:
                img_url = (
                    prod.get("image_front_url")
                    or prod.get("image_url")
                )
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
                source_url = prod.get("url") or (f"https://world.openfoodfacts.org/product/{code}" if code else None)

                results.append(
                    {
                        "product_name": prod_name,
                        "brand": brand if brand else None,
                        "category": query_info.category if query_info.category != "Other" else CATEGORY_PACKAGED_GROCERIES,
                        "image_url": img_url,
                        "thumbnail_url": thumb_url,
                        "source": self.name,
                        "source_url": source_url,
                        "license": "ODbL / CC BY-SA 3.0 (Open Food Facts contributors)",
                        "creator": prod.get("creator"),
                        "is_unbranded": False,
                    }
                )
                if len(results) >= limit:
                    break

            return results

        except Exception:
            return []
