import asyncio
import os
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import (
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_PACKAGED_GROCERIES,
    ProcessedQuery,
    dedupe_terms,
)

INDIAN_BRANDS = {
    "aavin", "idhayam", "aachi", "sakthi", "cothas", "leo", "narasu",
    "gold winner", "vvd", "anil", "manna", "lion", "grb", "udhaya krishna",
    "udhaiyam", "naga", "arokya", "hatsun", "bovonto", "kalimark", "sabena",
    "chandrika", "meera", "gokul santol", "cuticura", "milky mist",
    "dabur hommade", "tata sampann", "parachute", "britannia",
}


class OpenFoodFactsProvider(BaseImageProvider):
    name = "Open Food Facts"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 10.0):
        ua = user_agent or os.getenv(
            "OPENFOODFACTS_USER_AGENT",
            "StoreImageFinder/1.0 (contact: info@storeimagefinder.local)",
        )
        super().__init__(user_agent=ua, timeout=timeout)
        self.india_url = "https://in.openfoodfacts.org/cgi/search.pl"
        self.world_url = "https://world.openfoodfacts.org/cgi/search.pl"

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        if is_fresh_produce:
            return False
        return category in (CATEGORY_PACKAGED_GROCERIES, CATEGORY_BEVERAGES_SNACKS, "all", "Other")

    def _build_search_terms(self, query: str, query_info: ProcessedQuery) -> List[str]:
        """Build optimized search terms for Open Food Facts - minimal for speed."""
        terms = []
        base = query_info.normalized_query if query_info.normalized_query else query
        base_lower = base.strip().lower()

        if query_info.brand:
            brand_lower = query_info.brand.lower()
            # The normalized query already contains the brand. Never repeat it.
            if brand_lower in base_lower:
                terms.append(base_lower)
            else:
                terms.append(f"{brand_lower} {base_lower}")
            if brand_lower in INDIAN_BRANDS:
                terms.append(f"{base_lower} india")
        else:
            terms.append(base_lower)

        # Only 1 extra term for generic queries
        if not query_info.brand and len(terms) == 1:
            terms.append(f"{base_lower} food product")

        return dedupe_terms(terms, cap=2)  # Max 2 search terms for speed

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

        # Try India first, then world - only 1 attempt each, no retries on 503
        for base_url in [self.india_url, self.world_url]:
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
            except Exception:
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
            search_terms = self._build_search_terms(query, query_info)
            all_products = []

            for term in search_terms:
                if len(all_products) >= limit * 2:
                    break
                products = await self._fetch(client, term, limit)
                for p in products:
                    if p not in all_products:
                        all_products.append(p)

            results: List[dict] = []
            for prod in all_products:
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