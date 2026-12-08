import asyncio
import logging
from typing import Optional, List
import httpx
from fastapi import APIRouter, HTTPException, Query
from app.schemas.image_schema import (
    ImageResult,
    SearchResponse,
    BatchSearchRequest,
    BatchSearchResponse,
    ForwardSearchRequest,
    ForwardSearchResponse,
)
from app.services.image_search import ImageSearchService
from app.services.query_processor import process_query
from app.database.mongodb import (
    is_mongo_connected,
    find_cached_search,
    save_search_response_to_mongo,
)

logger = logging.getLogger("store_image_finder.api.search")
router = APIRouter(prefix="/api/search", tags=["Search"])
search_service = ImageSearchService()


@router.get("", response_model=SearchResponse)
@router.get("/", response_model=SearchResponse, include_in_schema=False)
async def search_product_images(
    q: str = Query(..., min_length=1, max_length=100, description="Product name, brand, or keyword"),
    limit: int = Query(5, ge=1, le=10, description="Maximum number of images to return (up to 5 recommended)"),
    category: Optional[str] = Query("all", description="Category filter (e.g. packaged_groceries, fruits_and_vegetables, all)"),
    unbranded: bool = Query(False, description="If True, returns only unbranded/generic commodity photos without commercial brand packaging"),
):
    """
    Search external open image providers for up to 5 real product images.
    - If previously searched and stored in MongoDB, retrieves instantly from MongoDB cache.
    - Otherwise executes live search, filters relevant images (without nulls), and stores
      all 5 images as a single response document in the Image_Search collection.
    """
    clean_q = q.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Search query cannot be empty or only whitespace")

    # Safely extract scalar values even if called directly with FastAPI Query defaults
    cat_str = category.default if hasattr(category, "default") else (category or "all")
    unbranded_bool = bool(unbranded.default if hasattr(unbranded, "default") else unbranded)
    limit_int = int(limit.default if hasattr(limit, "default") else (limit or 5))

    query_info = process_query(clean_q, requested_category=cat_str, unbranded=unbranded_bool)
    norm_q = query_info.normalized_query

    # 1. MongoDB Cache Retrieval: Check if product was previously searched & stored
    if is_mongo_connected():
        cached_doc = find_cached_search(
            query=clean_q,
            normalized_query=norm_q,
            unbranded_only=unbranded_bool,
        )
        if cached_doc and cached_doc.get("images"):
            cached_images = [ImageResult(**img) for img in cached_doc.get("images", [])]
            logger.info(f"[MongoDB Cache HIT] Retrieved {len(cached_images)} images for '{clean_q}' directly from MongoDB")
            return SearchResponse(
                query=cached_doc.get("query", clean_q),
                original_query=cached_doc.get("original_query", clean_q),
                detected_language=cached_doc.get("detected_language", query_info.detected_language),
                translated_query=cached_doc.get("translated_query", query_info.translated_query),
                brand=cached_doc.get("brand", query_info.brand),
                category=cached_doc.get("category", query_info.category),
                unbranded_only=unbranded_bool,
                total_results=len(cached_images),
                results=cached_images,
            )

    # 2. Cache MISS: Perform live provider search
    response = await search_service.search(
        query=clean_q,
        category_filter=cat_str,
        limit=limit_int,
        unbranded_only=unbranded_bool,
    )

    # 3. Store the 5 verified relevant images in MongoDB Image_Search collection
    if response.results and is_mongo_connected():
        try:
            save_search_response_to_mongo({
                "query": clean_q,
                "normalized_query": norm_q,
                "original_query": response.original_query,
                "translated_query": response.translated_query,
                "brand": response.brand,
                "category": response.category,
                "detected_language": response.detected_language,
                "unbranded_only": unbranded_bool,
                "images": [img.model_dump() for img in response.results],
            })
        except Exception as e:
            logger.warning(f"Notice on MongoDB search response storage: {e}")

    return response


@router.post("/batch", response_model=BatchSearchResponse)
async def search_batch_products(payload: BatchSearchRequest):
    """
    Batch search endpoint: search for multiple product images.
    Leverages MongoDB cache first, and persists new results.
    """
    if not payload.queries:
        raise HTTPException(status_code=400, detail="queries list cannot be empty")

    results: List[SearchResponse] = []
    for q in payload.queries:
        clean_q = q.strip()
        if not clean_q:
            continue

        query_info = process_query(clean_q, requested_category="all", unbranded=payload.unbranded)
        norm_q = query_info.normalized_query

        # Check cache
        if is_mongo_connected():
            cached_doc = find_cached_search(clean_q, norm_q, unbranded_only=payload.unbranded)
            if cached_doc and cached_doc.get("images"):
                cached_images = [ImageResult(**img) for img in cached_doc.get("images", [])]
                results.append(
                    SearchResponse(
                        query=cached_doc.get("query", clean_q),
                        original_query=cached_doc.get("original_query", clean_q),
                        detected_language=cached_doc.get("detected_language", query_info.detected_language),
                        translated_query=cached_doc.get("translated_query", query_info.translated_query),
                        brand=cached_doc.get("brand", query_info.brand),
                        category=cached_doc.get("category", query_info.category),
                        unbranded_only=payload.unbranded,
                        total_results=len(cached_images),
                        results=cached_images,
                    )
                )
                continue

        # Live search
        res = await search_service.search(
            query=clean_q,
            limit=payload.limit_per_query,
            unbranded_only=payload.unbranded,
        )

        if res.results and is_mongo_connected():
            try:
                save_search_response_to_mongo({
                    "query": clean_q,
                    "normalized_query": norm_q,
                    "original_query": res.original_query,
                    "translated_query": res.translated_query,
                    "brand": res.brand,
                    "category": res.category,
                    "detected_language": res.detected_language,
                    "unbranded_only": payload.unbranded,
                    "images": [img.model_dump() for img in res.results],
                })
            except Exception:
                pass

        results.append(res)

    return BatchSearchResponse(
        total_queries=len(results),
        results=results,
    )


@router.post("/forward", response_model=ForwardSearchResponse)
async def search_and_forward_to_external_api(payload: ForwardSearchRequest):
    """
    Search product images and automatically send/forward the data to an external API endpoint.
    - Searches MongoDB cache first (or live providers).
    - Sends clean JSON search data (relevance >= 0.70, zero nulls) to your external API via HTTP POST.
    - Returns the external API's response status and body.
    """
    clean_q = payload.query.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Search query cannot be empty")
    if not payload.external_api_url or not payload.external_api_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="external_api_url must be a valid HTTP or HTTPS URL")

    # 1. Execute search (or retrieve from Mongo cache)
    search_result = await search_product_images(
        q=clean_q,
        limit=payload.limit,
        category="all",
        unbranded=payload.unbranded,
    )

    # 2. Prepare clean JSON payload to send to external API (omits nulls)
    outgoing_payload = search_result.model_dump(exclude_none=True)

    # 3. Post to external API
    headers = {"Content-Type": "application/json"}
    if payload.headers:
        headers.update(payload.headers)

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(payload.external_api_url, json=outgoing_payload, headers=headers)
            
            try:
                ext_body = resp.json()
            except Exception:
                ext_body = resp.text

            return ForwardSearchResponse(
                status="success" if resp.is_success else "external_error",
                external_api_url=payload.external_api_url,
                external_status_code=resp.status_code,
                external_response=ext_body,
                search_data=search_result,
            )
    except Exception as e:
        logger.error(f"Failed to forward data to external API ({payload.external_api_url}): {e}")
        raise HTTPException(
            status_code=502,
            detail=f"Could not connect or send data to external API ({payload.external_api_url}): {str(e)}",
        )
