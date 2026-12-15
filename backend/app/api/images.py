import asyncio
import hashlib
import io
import logging
import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, urljoin

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from PIL import Image

from app.database.mongodb import is_mongo_connected, save_search_response_to_mongo
from app.services.image_validator import is_valid_url_syntax, is_allowed_domain
from app.services.query_processor import process_query
from app.services.rate_limiter import authenticated_rate_limit, ip_rate_limit

_proxy_ip_rl = ip_rate_limit("proxy")

logger = logging.getLogger("store_image_finder.api.images")
router = APIRouter(prefix="/api/images", tags=["Images"])

PROXY_TIMEOUT = 15.0
MAX_PROXY_BYTES = 12 * 1024 * 1024

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@router.get("/proxy")
async def proxy_image(
    url: str = Query(..., min_length=1, max_length=2048, description="Image URL to fetch"),
    _rl=Depends(_proxy_ip_rl),
):
    """
    Fetch an image on the server and return the bytes.

    Some product sites block direct hotlinking from a browser (403 or an empty
    image). This endpoint sends a normal browser User-Agent and a Referer from
    the same site, so those images can be displayed in the frontend.
    """
    # Validate initial URL (DNS resolution runs in a thread to avoid blocking the event loop)
    if not is_valid_url_syntax(url):
        raise HTTPException(status_code=400, detail="Image URL is not allowed")
    allowed = await asyncio.to_thread(is_allowed_domain, url)
    if not allowed:
        raise HTTPException(status_code=400, detail="Image URL is not allowed")

    current_url = url
    response = None
    # Follow redirects manually so every destination is validated (no TOCTOU bypass)
    for _ in range(5):
        parsed = urlparse(current_url)
        headers = {
            **BROWSER_HEADERS,
            "Referer": f"{parsed.scheme}://{parsed.netloc}/",
        }
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=PROXY_TIMEOUT) as client:
                response = await client.get(current_url, headers=headers)
        except httpx.TimeoutException:
            raise HTTPException(status_code=504, detail="Image server timed out")
        except httpx.HTTPError as e:
            logger.warning(f"Image proxy fetch failed for {current_url[:120]}: {e}")
            raise HTTPException(status_code=502, detail="Could not fetch image")

        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("location")
            if not location:
                raise HTTPException(status_code=502, detail="Image server returned a redirect without location")
            next_url = urljoin(current_url, location)
            if not is_valid_url_syntax(next_url):
                raise HTTPException(status_code=400, detail="Image URL is not allowed")
            allowed = await asyncio.to_thread(is_allowed_domain, next_url)
            if not allowed:
                raise HTTPException(status_code=400, detail="Image URL is not allowed")
            current_url = next_url
            continue
        break
    else:
        raise HTTPException(status_code=502, detail="Too many redirects")

    if response is None or response.status_code != 200:
        raise HTTPException(status_code=502, detail=f"Image server returned {response.status_code if response else 'no response'}")

    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=502, detail="URL did not return an image")

    content = response.content
    if not content:
        raise HTTPException(status_code=502, detail="Image server returned an empty body")
    if len(content) > MAX_PROXY_BYTES:
        raise HTTPException(status_code=413, detail="Image is too large")

    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "Access-Control-Allow-Origin": "*",
        },
    )


MAX_CURATED_UPLOAD_BYTES = 5 * 1024 * 1024
CURATED_STORAGE_DIR = Path(__file__).resolve().parents[2] / "storage" / "selected_images"


def _maybe_remove_background(image_bytes: bytes) -> bytes:
    """Optionally remove background with rembg if installed (optional dependency)."""
    try:
        from rembg import remove  # type: ignore
        return remove(image_bytes)
    except ImportError:
        logger.info("rembg not installed; storing curated upload without background removal")
        return image_bytes


@router.post("/curated")
async def upload_curated_product_image(
    file: UploadFile = File(...),
    product_name: str = Form(..., min_length=1, max_length=120),
    brand: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    remove_background: bool = Form(False),
    _auth=Depends(authenticated_rate_limit("search:write")),
):
    """Store a verified, store-uploaded curated product photo.

    Curated images get highest cache priority and are never overwritten by
    automatic search results. Optional rembg background removal is supported
    when rembg is installed.
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(raw) > MAX_CURATED_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded image exceeds 5 MB limit")

    try:
        im = Image.open(io.BytesIO(raw))
        im.verify()
        im = Image.open(io.BytesIO(raw)).convert("RGBA" if remove_background else "RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image file")

    out_bytes = raw
    ext = ".png"
    if remove_background:
        out_bytes = _maybe_remove_background(raw)
    else:
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        out_bytes = buf.getvalue()

    CURATED_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(out_bytes).hexdigest()[:16]
    filename = f"curated_{digest}{ext}"
    target = CURATED_STORAGE_DIR / filename
    target.write_bytes(out_bytes)

    qi = process_query(product_name.strip(), requested_category=category or "all")
    final_brand = (brand or "").strip() or qi.brand
    final_cat = (category or "").strip() or qi.category
    static_url = f"/static/images/{filename}"

    curated_item = {
        "product_name": product_name.strip(),
        "brand": final_brand,
        "category": final_cat,
        "image_url": static_url,
        "thumbnail_url": static_url,
        "source": "Curated Upload",
        "license": "Store Curated Upload",
        "creator": "Store Admin",
        "match_type": "exact_product",
        "relevance": 1.0,
        "is_unbranded": False,
        "is_curated": True,
    }

    cached = False
    if is_mongo_connected():
        cached = save_search_response_to_mongo({
            "query": product_name.strip(),
            "normalized_query": qi.normalized_query,
            "original_query": product_name.strip(),
            "translated_query": qi.translated_query,
            "brand": final_brand,
            "category": final_cat,
            "detected_language": qi.detected_language,
            "unbranded_only": False,
            "is_curated": True,
            "images": [curated_item],
        })

    return {
        "status": "stored",
        "cached_in_mongo": cached,
        "image": curated_item,
    }
