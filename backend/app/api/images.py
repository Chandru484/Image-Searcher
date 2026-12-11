import asyncio
import logging
from urllib.parse import urlparse, urljoin

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.services.image_validator import is_valid_url_syntax, is_allowed_domain
from app.services.rate_limiter import ip_rate_limit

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
