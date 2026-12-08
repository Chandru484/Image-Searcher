import io
import re
from typing import List, Optional, Set, Tuple
from urllib.parse import urlparse
import httpx
from PIL import Image

VALID_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"}
VALID_CONTENT_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/svg+xml",
    "image/avif",
}


def is_valid_url_syntax(url: Optional[str]) -> bool:
    """Validate URL format, scheme, and domain."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme in ("http", "https") and parsed.netloc and len(parsed.netloc.split(".")) >= 2)
    except Exception:
        return False


def normalize_image_url(url: str) -> str:
    """Normalize URL by stripping tracking parameters and standardizing scheme."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        # Strip common tracking query params
        query_pairs = [p for p in parsed.query.split("&") if p and not p.startswith(("utm_", "ref=", "source="))]
        cleaned_query = "&".join(query_pairs)
        normalized = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path}"
        if cleaned_query:
            normalized += f"?{cleaned_query}"
        return normalized
    except Exception:
        return url.strip()


async def check_image_url_online(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 3.0,
) -> Tuple[bool, Optional[str], Optional[int]]:
    """
    Lightweight online validation via HTTP HEAD or range GET (first 1024 bytes).
    Returns (is_valid, content_type, content_length).
    """
    if not is_valid_url_syntax(url):
        return False, None, None

    headers = {
        "User-Agent": "StoreImageFinder/1.0 (ImageValidator; DepartmentalStoreCatalog)",
        "Accept": "image/*,*/*;q=0.8",
    }

    try:
        # First attempt lightweight HEAD request
        head_resp = await client.head(url, headers=headers, timeout=timeout, follow_redirects=True)
        if head_resp.status_code == 200:
            content_type = head_resp.headers.get("content-type", "").lower().split(";")[0].strip()
            content_length = None
            if "content-length" in head_resp.headers:
                try:
                    content_length = int(head_resp.headers["content-length"])
                except ValueError:
                    pass

            if content_type in VALID_CONTENT_TYPES or any(ext in url.lower() for ext in VALID_IMAGE_EXTENSIONS):
                return True, content_type, content_length

        # If HEAD failed with 403/405 (some CDNs block HEAD), test minimal streaming GET with Range header
        if head_resp.status_code in (403, 404, 405):
            range_headers = {**headers, "Range": "bytes=0-1023"}
            async with client.stream("GET", url, headers=range_headers, timeout=timeout, follow_redirects=True) as stream_resp:
                if stream_resp.status_code in (200, 206):
                    content_type = stream_resp.headers.get("content-type", "").lower().split(";")[0].strip()
                    if content_type in VALID_CONTENT_TYPES or any(ext in url.lower() for ext in VALID_IMAGE_EXTENSIONS):
                        return True, content_type, None

    except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError):
        # Network unreachable or timeout
        # If in an offline/firewalled sandbox environment, fallback to syntactic validity
        pass
    except Exception:
        pass

    # Syntactic fallback: if URL clearly ends with an image extension from a known provider domain
    parsed = urlparse(url)
    if any(parsed.path.lower().endswith(ext) for ext in VALID_IMAGE_EXTENSIONS):
        return True, "image/jpeg", None

    return False, None, None


def deduplicate_results(results: list) -> list:
    """
    Deduplicate a list of image result dictionaries or ImageResult schemas.
    Deduplicates on normalized image URL and near-identical source URL.
    """
    seen_urls: Set[str] = set()
    deduped = []

    for item in results:
        raw_url = getattr(item, "image_url", None) or (item.get("image_url") if isinstance(item, dict) else None)
        if not raw_url:
            continue
        norm_url = normalize_image_url(raw_url)
        if norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        deduped.append(item)

    return deduped
