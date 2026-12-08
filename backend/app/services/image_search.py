import asyncio
import logging
from typing import List, Optional
import httpx

from app.schemas.image_schema import ImageResult, SearchResponse
from app.services.query_processor import (
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_FRUITS_VEGETABLES,
    CATEGORY_HOUSEHOLD_PRODUCTS,
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_PERSONAL_CARE,
    ProcessedQuery,
    process_query,
)
from app.services.image_validator import deduplicate_results, is_valid_url_syntax
from app.services.image_ranker import rank_and_filter_results
from app.providers.openfoodfacts import OpenFoodFactsProvider
from app.providers.openbeautyfacts import OpenBeautyFactsProvider
from app.providers.openproductsfacts import OpenProductsFactsProvider
from app.providers.wikimedia import WikimediaCommonsProvider
from app.providers.openverse import OpenverseProvider
from app.providers.google import GoogleImageProvider

logger = logging.getLogger("store_image_finder.search")


class ImageSearchService:
    def __init__(self):
        self.food_provider = OpenFoodFactsProvider()
        self.beauty_provider = OpenBeautyFactsProvider()
        self.products_provider = OpenProductsFactsProvider()
        self.wikimedia_provider = WikimediaCommonsProvider()
        self.openverse_provider = OpenverseProvider()
        self.google_provider = GoogleImageProvider()

    def select_providers(self, query_info: ProcessedQuery, unbranded_only: bool = False):
        """
        Dynamically prioritize secondary open public providers based on detected category.
        Google Images is handled separately as the primary tier.
        """
        cat = query_info.category

        if unbranded_only or query_info.is_fresh_produce or cat == CATEGORY_FRUITS_VEGETABLES:
            # Produce / Unbranded: Wikimedia Commons is best, Openverse is fallback
            return [self.wikimedia_provider, self.openverse_provider]

        if cat == CATEGORY_PERSONAL_CARE:
            # Cosmetics/care: Open Beauty Facts, then Open Food Facts, then Wikimedia/Openverse
            return [self.beauty_provider, self.food_provider, self.wikimedia_provider, self.openverse_provider]

        if cat == CATEGORY_HOUSEHOLD_PRODUCTS:
            # Detergents/cleaning: Open Products Facts, Wikimedia, Openverse
            return [self.products_provider, self.wikimedia_provider, self.openverse_provider]

        if cat in (CATEGORY_PACKAGED_GROCERIES, CATEGORY_BEVERAGES_SNACKS):
            # Packaged foods: Open Food Facts is best, Wikimedia, Openverse
            return [self.food_provider, self.wikimedia_provider, self.openverse_provider]

        # General / All: Query all open providers
        return [
            self.food_provider,
            self.beauty_provider,
            self.products_provider,
            self.wikimedia_provider,
            self.openverse_provider,
        ]

    async def search(
        self,
        query: str,
        category_filter: Optional[str] = "all",
        limit: int = 5,
        unbranded_only: bool = False,
    ) -> SearchResponse:
        """
        Execute unified product image search with two-tier waterfall logic:
        - Tier 1: Search Google Images FIRST (if configured).
        - Tier 2: If Google returns fewer than `limit` results (or fails/not configured),
                  search the remaining open sources (Open Food Facts, Open Beauty Facts,
                  Open Products Facts, Wikimedia Commons, Openverse).
        """
        query_info = process_query(query, requested_category=category_filter, unbranded=unbranded_only)
        if not query_info.normalized_query:
            return SearchResponse(
                query=query,
                original_query=query,
                detected_language=query_info.detected_language,
                translated_query=query_info.translated_query,
                brand=query_info.brand,
                category=query_info.category,
                unbranded_only=unbranded_only,
                total_results=0,
                results=[],
            )

        limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
        async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
            aggregated_raw: List[dict] = []

            # -----------------------------------------------------------
            # Tier 1: Search Google Images FIRST
            # -----------------------------------------------------------
            if self.google_provider.is_configured:
                logger.info(f"Tier 1 (Priority): Searching Google Images first for '{query_info.raw_query}'...")
                try:
                    google_results = await self.google_provider.search(
                        client=client,
                        query=query_info.raw_query,
                        query_info=query_info,
                        limit=limit * 2,
                    )
                    if google_results:
                        logger.info(f"Google Images returned {len(google_results)} verified results.")
                        aggregated_raw.extend(google_results)
                except Exception as e:
                    logger.warning(f"Google Image provider error: {e}")

            # -----------------------------------------------------------
            # Tier 2: Search Remaining Sources (if more images needed)
            # -----------------------------------------------------------
            if len(aggregated_raw) < limit:
                remaining_providers = self.select_providers(query_info, unbranded_only=unbranded_only)
                logger.info(
                    f"Tier 2: Searching remaining sources {[p.name for p in remaining_providers]} "
                    f"(currently have {len(aggregated_raw)}/{limit} images)..."
                )

                tasks = [
                    provider.search(
                        client=client,
                        query=query_info.raw_query,
                        query_info=query_info,
                        limit=limit * 2,
                    )
                    for provider in remaining_providers
                ]

                results_nested = await asyncio.gather(*tasks, return_exceptions=True)

                for idx, res in enumerate(results_nested):
                    provider_name = remaining_providers[idx].name
                    if isinstance(res, Exception):
                        logger.warning(f"Provider {provider_name} failed: {res}")
                        continue
                    if isinstance(res, list):
                        aggregated_raw.extend(res)

                # Fallback if filtered category returned 0 results
                if not aggregated_raw and category_filter and category_filter.lower() not in ("all", "", "any") and not unbranded_only:
                    fallback_info = process_query(query, requested_category="all")
                    all_fallback = [
                        self.food_provider,
                        self.beauty_provider,
                        self.products_provider,
                        self.wikimedia_provider,
                        self.openverse_provider,
                    ]
                    fb_tasks = [
                        p.search(client=client, query=fallback_info.raw_query, query_info=fallback_info, limit=limit * 2)
                        for p in all_fallback
                    ]
                    fb_nested = await asyncio.gather(*fb_tasks, return_exceptions=True)
                    for r in fb_nested:
                        if isinstance(r, list):
                            aggregated_raw.extend(r)

        valid_raw = [
            item for item in aggregated_raw
            if is_valid_url_syntax(item.get("image_url"))
        ]

        deduped = deduplicate_results(valid_raw)

        ranked_results: List[ImageResult] = rank_and_filter_results(
            raw_results=deduped,
            query_info=query_info,
            limit=limit,
        )

        return SearchResponse(
            query=query_info.raw_query,
            original_query=query_info.original_query,
            detected_language=query_info.detected_language,
            translated_query=query_info.translated_query,
            brand=query_info.brand,
            category=query_info.category,
            unbranded_only=unbranded_only,
            total_results=len(ranked_results),
            results=ranked_results,
        )
