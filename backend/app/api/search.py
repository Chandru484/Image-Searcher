import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional, List
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from app.schemas.image_schema import (
    ImageResult,
    SearchResponse,
    BatchSearchRequest,
    BatchSearchResponse,
    ForwardSearchRequest,
    ForwardSearchResponse,
)
from app.services.image_search import ImageSearchService
from app.services.image_search_manager import ImageSearchManager
from app.services.query_processor import process_query
from app.database.mongodb import (
    is_mongo_connected,
    find_cached_search,
    filter_cached_images,
    save_search_response_to_mongo,
)
from app.services.image_validator import score_image_quality, is_allowed_domain
from app.services.telemetry import log_search_event
from app.services.rate_limiter import public_search_rate_limit
from app.services import ai_cache_verifier

# Shared public-route rate-limit dependency (no-op unless RATE_LIMIT_ENABLED).
_public_search_rl = public_search_rate_limit()

logger = logging.getLogger("store_image_finder.api.search")
router = APIRouter(prefix="/api/search", tags=["Search"])
search_service = ImageSearchService()
search_manager = ImageSearchManager()


def _cache_check_limit() -> int:
    """How many cached images may be checked online. Zero means no checks."""
    try:
        return max(0, int(os.getenv("CACHE_IMAGE_CHECK_LIMIT", "0")))
    except (TypeError, ValueError):
        return 0


def _cache_needs_provider_refresh(cached_doc: dict) -> bool:
    """Stage 3.71: a cached doc with zero DDGS Images results may be stale —
    e.g. written while DDGS was failing — and would suppress live DDGS
    discovery forever. Refresh once per CACHE_PROVIDER_MIX_TTL_SECONDS when
    the primary provider is enabled but absent from the stored mix.
    Docs that already contain DDGS results, or were provider-checked
    recently, are served from cache as before."""
    try:
        from app.providers.ddgs import DDGS_AVAILABLE
    except Exception:
        return False
    if not DDGS_AVAILABLE:
        return False
    sources = {
        (img.get("source") or "") for img in (cached_doc.get("images") or [])
        if isinstance(img, dict)
    }
    if "DDGS Images" in sources:
        return False
    checked = cached_doc.get("provider_mix_checked_at")
    if checked is None:
        return True
    try:
        if isinstance(checked, str):
            checked = datetime.fromisoformat(checked.replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - checked).total_seconds()
    except Exception:
        return True
    try:
        ttl = float(os.getenv("CACHE_PROVIDER_MIX_TTL_SECONDS", "21600"))
    except (TypeError, ValueError):
        ttl = 21600.0
    return age > ttl


async def _drop_dead_images(
    images: List[ImageResult],
    timeout: float = 4.0,
    max_checks: Optional[int] = None,
) -> List[ImageResult]:
    """
    Remove images whose host returns an error, so the UI shows no broken cards.
    The online check is bounded: by default a cache hit downloads nothing.
    Set CACHE_IMAGE_CHECK_LIMIT to check at most that many images.
    """
    if not images:
        return images

    check_limit = _cache_check_limit() if max_checks is None else max_checks
    if check_limit <= 0:
        return images

    checked = images[:check_limit]
    unchecked = images[check_limit:]

    limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        scores = await asyncio.gather(
            *[
                asyncio.wait_for(score_image_quality(client, img.image_url), timeout=timeout)
                for img in checked
            ],
            return_exceptions=True,
        )

    kept = []
    for img, score in zip(checked, scores):
        # None means the check failed; keep the image. 0.0 means a dead link.
        if isinstance(score, Exception) or score is None or score > 0:
            kept.append(img)

    return kept + unchecked


@router.get("", response_model=SearchResponse)
@router.get("/", response_model=SearchResponse, include_in_schema=False)
async def search_product_images(
    q: str = Query(..., min_length=1, max_length=100, description="Product name, brand, or keyword"),
    limit: int = Query(5, ge=1, le=10, description="Maximum number of images to return (up to 5 recommended)"),
    category: Optional[str] = Query("all", description="Category filter (e.g. packaged_groceries, fruits_and_vegetables, all)"),
    unbranded: bool = Query(False, description="If True, returns only unbranded/generic commodity photos without commercial brand packaging"),
    source: Optional[str] = Query(None, description="Provider filter (e.g. Tavily Images, Open Food Facts, Openverse, DDGS Images)"),
    _rl=Depends(_public_search_rl),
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
    source_str = source.default if hasattr(source, "default") else source
    source_str = (source_str or "").strip()
    if source_str.lower() in ("", "all"):
        source_str = None

    query_info = process_query(clean_q, requested_category=cat_str, unbranded=unbranded_bool)
    norm_q = query_info.normalized_query
    explicit_category = cat_str.strip().lower() not in ("", "all", "any")

    # 1. MongoDB Cache Retrieval: Check if product was previously searched & stored
    if is_mongo_connected() and not source_str:
        cached_doc = find_cached_search(
            query=clean_q,
            normalized_query=norm_q,
            unbranded_only=unbranded_bool,
            category=query_info.category if explicit_category else None,
        )
        serve_cached = bool(cached_doc and cached_doc.get("images"))
        if serve_cached and _cache_needs_provider_refresh(cached_doc):
            # Stage 3.71: doc has zero DDGS Images results and hasn't been
            # provider-checked recently — likely written while DDGS was
            # failing. Bypass once per TTL so live DDGS discovery can
            # repopulate the cache instead of serving fact-only results.
            logger.info(
                "[MongoDB Cache STALE-MIX] %s has no DDGS Images results; "
                "running live search to refresh provider mix",
                clean_q,
            )
            log_search_event(
                "cache",
                query=clean_q,
                status="provider_mix_refresh",
                category=query_info.category,
                limit=limit_int,
            )
            serve_cached = False

        if serve_cached:
            # Apply the relevance contract and the requested limit to cached data.
            cached_images = filter_cached_images(
                cached_doc.get("images", []), limit=limit_int, query_info=query_info
            )
            cached_images = [ImageResult(**img) for img in cached_images]

            # Stage 3.70B: when AI verification is enabled, drop images with a
            # confident negative verdict and schedule bounded background
            # re-verification of images lacking fresh ai_* metadata. The API
            # response is never delayed; verdicts persist for later hits.
            if ai_cache_verifier.ai_verify_on_search():
                cached_images = [
                    img for img in cached_images
                    if not ai_cache_verifier.is_ai_rejected(img)
                ]
                if cached_images and ai_cache_verifier.has_eligible_cached_images(
                    cached_doc, query_info
                ):
                    ai_cache_verifier.schedule_cached_ai_verification(
                        doc=cached_doc,
                        query_info=query_info,
                        ai_manager=search_manager.ai_manager,
                        doc_getter=lambda: find_cached_search(
                            query=clean_q,
                            normalized_query=norm_q,
                            unbranded_only=unbranded_bool,
                            category=query_info.category if explicit_category else None,
                        ),
                    )

            cached_images = await _drop_dead_images(cached_images)

            if cached_images:
                cached_counts = {}
                for img in cached_images:
                    name = (img.source or "unknown").strip() or "unknown"
                    cached_counts[name] = cached_counts.get(name, 0) + 1
                cached_summary = ", ".join(
                    f"{name}={count}" for name, count in sorted(cached_counts.items(), key=lambda pair: (-pair[1], pair[0]))
                ) or "none"
                logger.info(
                    f"[MongoDB Cache HIT] Retrieved {len(cached_images)} images "
                    f"from cache (stored sources: {cached_summary})"
                )
                log_search_event(
                    "cache",
                    query=clean_q,
                    status="hit",
                    category=query_info.category,
                    limit=limit_int,
                    results=len(cached_images),
                )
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

        log_search_event(
            "cache",
            query=clean_q,
            status="miss",
            category=query_info.category,
            limit=limit_int,
        )

    # 2. Cache MISS: Perform live provider search
    response = await search_service.search(
        query=clean_q,
        category_filter=cat_str,
        limit=limit_int,
        unbranded_only=unbranded_bool,
        source_filter=source_str,
    )

    # 3. Store verified relevant images in MongoDB Image_Search collection.
    #    A request with an explicit category is not cached, because one cache
    #    key must not hold results for a different category.
    if response.results and is_mongo_connected() and not source_str and not explicit_category:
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
async def search_batch_products(payload: BatchSearchRequest, _rl=Depends(_public_search_rl)):
    """
    Batch search endpoint: search for multiple product images.
    Leverages MongoDB cache first, and persists new results.
    """
    if not payload.queries:
        raise HTTPException(status_code=400, detail="queries list cannot be empty")

    from app.services.image_search_manager import TAVILY_MAX_CALLS_PER_BATCH
    import asyncio
    batch_budget = {"remaining": TAVILY_MAX_CALLS_PER_BATCH, "lock": asyncio.Lock(), "attempted": 0, "completed": 0}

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
            serve_cached = bool(cached_doc and cached_doc.get("images"))
            if serve_cached and _cache_needs_provider_refresh(cached_doc):
                logger.info("[MongoDB Cache STALE-MIX] batch %s lacks DDGS results; live search", clean_q)
                serve_cached = False
            if serve_cached:
                cached_images = filter_cached_images(
                    cached_doc.get("images", []),
                    limit=payload.limit_per_query,
                    query_info=query_info,
                )
                cached_images = [ImageResult(**img) for img in cached_images]
                if ai_cache_verifier.ai_verify_on_search():
                    cached_images = [
                        img for img in cached_images
                        if not ai_cache_verifier.is_ai_rejected(img)
                    ]
                    if cached_images and ai_cache_verifier.has_eligible_cached_images(
                        cached_doc, query_info
                    ):
                        ai_cache_verifier.schedule_cached_ai_verification(
                            doc=cached_doc,
                            query_info=query_info,
                            ai_manager=search_manager.ai_manager,
                            doc_getter=lambda: find_cached_search(
                                clean_q, norm_q, unbranded_only=payload.unbranded
                            ),
                        )
                log_search_event(
                    "cache",
                    query=clean_q,
                    status="hit",
                    limit=payload.limit_per_query,
                    results=len(cached_images),
                )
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
            tavily_budget=batch_budget,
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
async def search_and_forward_to_external_api(payload: ForwardSearchRequest, _rl=Depends(_public_search_rl)):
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

    # SSRF protection: reject private/loopback/link-local/reserved/metadata destinations
    if not await asyncio.to_thread(is_allowed_domain, payload.external_api_url):
        raise HTTPException(status_code=400, detail="external_api_url destination is not allowed")

    # Optional allowlist of permitted hosts
    allowed_hosts_raw = os.getenv("FORWARD_ALLOWED_HOSTS", "").strip()
    if allowed_hosts_raw:
        from urllib.parse import urlparse

        _host = (urlparse(payload.external_api_url).hostname or "").lower()
        _allowed = [h.strip().lower() for h in allowed_hosts_raw.split(",") if h.strip()]
        if _host not in _allowed:
            raise HTTPException(status_code=400, detail="external_api_url host is not in the allowed list")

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
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            resp = await client.post(payload.external_api_url, json=outgoing_payload, headers=headers)

        if 300 <= resp.status_code < 400:
            raise HTTPException(status_code=400, detail="external_api_url redirects are not allowed")

        try:
            ext_body = resp.json()
        except Exception:
            ext_body = resp.text

        return ForwardSearchResponse(
            status="success" if 200 <= resp.status_code < 300 else "external_error",
            external_api_url=payload.external_api_url,
            external_status_code=resp.status_code,
            external_response=ext_body,
            search_data=search_result,
        )
    except Exception as e:
        logger.error(f"Failed to forward data to external API ({payload.external_api_url}): {e}")
        raise HTTPException(
            status_code=502,
            detail="Could not connect or send data to external API",
        )


@router.get("/debug/providers", tags=["Debug"])
async def debug_provider_status():
    """Get status of all providers."""
    if os.getenv("DEBUG_ENDPOINTS_ENABLED", "false").lower() != "true":
        raise HTTPException(status_code=404, detail="Not Found")
    return search_manager.get_provider_status()


@router.get("/debug/provider/{provider_name}", response_model=SearchResponse, tags=["Debug"])
async def debug_single_provider(
    provider_name: str,
    q: str = Query(..., min_length=1, max_length=100, description="Product name to search"),
    limit: int = Query(5, ge=1, le=10),
):
    """
    Debug: Search using a SINGLE provider by name.
    Useful for evaluating which providers return relevant images.

    Available providers: DDGS Images, Open Food Facts, Open Beauty Facts,
    Open Products Facts, Openverse, Tavily Images
    """
    if os.getenv("DEBUG_ENDPOINTS_ENABLED", "false").lower() != "true":
        raise HTTPException(status_code=404, detail="Not Found")
    # Find provider
    target_config = None
    for config in search_manager.providers:
        if config.name.lower() == provider_name.lower():
            target_config = config
            break

    if not target_config:
        available = [c.name for c in search_manager.providers]
        raise HTTPException(
            status_code=404,
            detail=f"Provider '{provider_name}' not found. Available: {available}"
        )

    query_info = process_query(q, requested_category="all", unbranded=False)

    limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        result = await search_manager._search_with_timeout(
            config=target_config,
            client=client,
            query=q,
            query_info=query_info,
            limit=limit,
        )

    if not result.success:
        raise HTTPException(status_code=502, detail=f"Provider error: {result.error}")

    # Convert to ImageResult format
    images = []
    for img in result.images:
        images.append(ImageResult(
            product_name=img.get("product_name", q),
            brand=img.get("brand"),
            category=img.get("category", query_info.category),
            image_url=img["image_url"],
            thumbnail_url=img.get("thumbnail_url", img["image_url"]),
            source=img.get("source", target_config.name),
            source_url=img.get("source_url"),
            license=img.get("license"),
            creator=img.get("creator"),
            relevance=1.0,
            match_type="exact_product",
        ))

    return SearchResponse(
        query=q,
        original_query=q,
        detected_language=query_info.detected_language,
        translated_query=query_info.translated_query,
        brand=query_info.brand,
        category=query_info.category,
        unbranded_only=False,
        total_results=len(images),
        results=images,
    )
