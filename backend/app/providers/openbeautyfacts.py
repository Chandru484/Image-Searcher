import os
from typing import List, Optional
import httpx
from app.providers.base import BaseImageProvider
from app.services.query_processor import CATEGORY_PERSONAL_CARE, ProcessedQuery, dedupe_terms

BEAUTY_BRANDS = {
    "dove", "colgate", "close up", "closeup", "dant kanti", "himalaya", "dabur",
    "santoor", "medimix", "cinthol", "mysore sandal", "pears", "hamam",
    "nivea", "head & shoulders", "head and shoulders", "pantene", "garnier",
    "lux", "lifebuoy", "dettol", "pepsodent", "sensodyne", "vaseline",
    "ponds", "pond's", "gillette", "whisper", "stayfree", "chandrika",
    "meera", "clinic plus", "gokul santol", "cuticura",
}


class OpenBeautyFactsProvider(BaseImageProvider):
    name = "Open Beauty Facts"

    def __init__(self, user_agent: Optional[str] = None, timeout: float = 10.0):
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

    def _build_search_terms(self, query: str, query_info: ProcessedQuery) -> List[str]:
        """Build optimized search terms for Open Beauty Facts."""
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
            terms.append(brand_lower)
        else:
            terms.append(base_lower)
            for product in ("soap", "shampoo", "toothpaste", "cream", "lotion", "oil"):
                if product in base_lower:
                    terms.append(f"{product} bottle")
                    terms.append(f"{product} packaging")
                    break

        if query_info.cleaned_terms and query_info.cleaned_terms != query:
            terms.append(query_info.cleaned_terms)

        # Add personal care specific terms to filter out non-personal care items
        if not query_info.brand:
            terms.append(f"{base_lower} personal care product")
            terms.append(f"{base_lower} toiletry")
            terms.append(f"{base_lower} supermarket")

        return dedupe_terms(terms, cap=5)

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

        try:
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
        except Exception:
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