"""External (server-to-server) image search API.

Stable contract for the main backend: POST /api/v1/image-search accepts a
single product_name plus optional brand/category/variant/language fields and
always returns at most 5 relevance-filtered images. Reuses the existing
query processor, provider orchestration, ranker and cache - no duplicated
search logic. Requires the "search:read" API-key permission.
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.services.image_search import ImageSearchService
from app.services.query_processor import process_query
from app.services.rate_limiter import authenticated_rate_limit

logger = logging.getLogger("store_image_finder.api.external")

router = APIRouter(prefix="/api/v1", tags=["External API"])

EXTERNAL_RESULT_LIMIT = 5


class ExternalImageSearchRequest(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=200,
                              description="Product name; may include brand, size, quantity, model or variant")
    brand: Optional[str] = Field(None, max_length=100,
                                 description="Explicit brand; when supplied, results must match it")
    category: Optional[str] = Field(None, max_length=60,
                                    description="Optional category hint (e.g. packaged_groceries, baby_care)")
    variant: Optional[str] = Field(None, max_length=100,
                                   description="Optional variant/size/model appended to the product query")
    language: Optional[str] = Field(None, max_length=20,
                                    description="Optional language hint; detection is automatic when omitted")


class ExternalImageResult(BaseModel):
    product_name: str
    brand: Optional[str] = None
    category: str
    image_url: str
    thumbnail_url: Optional[str] = None
    source: str
    source_url: Optional[str] = None
    license: Optional[str] = None
    creator: Optional[str] = None
    match_type: str
    relevance: float
    is_unbranded: bool = False


class ExternalImageSearchResponse(BaseModel):
    success: bool
    product_name: str
    brand: Optional[str] = None
    category: Optional[str] = None
    variant: Optional[str] = None
    language: Optional[str] = None
    query: str
    original_query: Optional[str] = None
    normalized_query: Optional[str] = None
    translated_query: Optional[str] = None
    detected_language: Optional[str] = None
    total_results: int
    results: List[ExternalImageResult] = []
    error: Optional[str] = None


_service = ImageSearchService()


@router.post("/image-search", response_model=ExternalImageSearchResponse)
async def external_image_search(
    payload: ExternalImageSearchRequest,
    # authenticated_rate_limit enforces search:read FIRST, then applies
    # api_key/tenant buckets + concurrency semaphores (no-op when disabled).
    _rl=Depends(authenticated_rate_limit("search:read")),
):
    """
    Search for up to 5 genuine product images for the main backend.

    - `product_name` is required; brand/size/model text inside it is used.
    - `brand`, when supplied, constrains results to that brand.
    - `variant` is appended to the product query when not already present.
    - `category` acts as a hint; `language` is echoed (auto-detection applies).
    - Result limit is fixed at 5 and cannot be changed by callers.
    """
    product_name = payload.product_name.strip()
    if not product_name:
        raise HTTPException(status_code=400, detail="product_name cannot be empty")

    variant = (payload.variant or "").strip()
    brand = (payload.brand or "").strip()
    category = (payload.category or "").strip()
    language = (payload.language or "").strip()

    # Compose the effective query: product name + variant when not redundant.
    query_text = product_name
    if variant and variant.lower() not in product_name.lower():
        query_text = f"{product_name} {variant}"

    query_info = process_query(
        query_text,
        requested_category=category if category.lower() not in ("", "all", "any") else "all",
        unbranded=False,
    )

    # Explicit brand wins over whatever the text implied.
    if brand:
        from app.services.query_processor import normalize_text
        query_info.brand = normalize_text(brand)
        if query_info.is_brand_only:
            query_info.is_brand_only = False

    try:
        resp = await _service.search(
            query=query_text,
            category_filter=category or "all",
            limit=EXTERNAL_RESULT_LIMIT,
            unbranded_only=False,
        )
    except Exception as e:
        logger.warning("External image search failed: %s", type(e).__name__)
        return ExternalImageSearchResponse(
            success=False,
            product_name=product_name,
            brand=brand or None,
            category=category or None,
            variant=variant or None,
            language=language or None,
            query=query_text,
            error=f"search_failed: {type(e).__name__}",
            total_results=0,
        )

    data = resp.model_dump()
    return ExternalImageSearchResponse(
        success=True,
        product_name=product_name,
        brand=brand or data.get("brand"),
        category=category or data.get("category"),
        variant=variant or None,
        language=language or data.get("detected_language"),
        query=query_text,
        original_query=data.get("original_query"),
        normalized_query=data.get("normalized_query"),
        translated_query=data.get("translated_query"),
        detected_language=data.get("detected_language"),
        total_results=data.get("total_results", 0),
        results=[ExternalImageResult(**r) for r in data.get("results", [])[:EXTERNAL_RESULT_LIMIT]],
    )
