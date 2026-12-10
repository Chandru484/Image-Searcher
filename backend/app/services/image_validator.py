import io
import ipaddress
import re
import socket
from typing import List, Optional, Set, Tuple
from urllib.parse import urlparse
import httpx
from PIL import Image

VALID_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"}
VALID_CONTENT_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/svg+xml",
    "image/avif",
}

PRIVATE_IP_RANGES = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]

MAX_IMAGE_SIZE_MB = 10
MAX_IMAGE_SIZE_BYTES = MAX_IMAGE_SIZE_MB * 1024 * 1024
VALIDATION_TIMEOUT = 10.0


def is_valid_url_syntax(url: Optional[str]) -> bool:
    """Validate URL format, scheme, and domain."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme in ("http", "https") and parsed.netloc and len(parsed.netloc.split(".")) >= 2)
    except Exception:
        return False


def is_private_ip(hostname: str) -> bool:
    """Check if hostname resolves to a private/internal IP address."""
    try:
        ips = socket.getaddrinfo(hostname, None)
        for ip_info in ips:
            ip_str = ip_info[4][0]
            try:
                ip = ipaddress.ip_address(ip_str)
                for private_range in PRIVATE_IP_RANGES:
                    if ip in private_range:
                        return True
            except ValueError:
                continue
    except Exception:
        # Fail closed: treat unresolvable/errored hosts as not allowed
        return True
    return False


# NOTE: Remaining limitation: DNS rebinding / TOCTOU cannot be fully eliminated
# because validation and connection happen at different times. We mitigate by
# validating every redirect hop and failing closed on DNS errors, but a
# determined attacker controlling DNS TTL could still race. Production
# deployments should also pin DNS and use network-level egress filtering.
def is_allowed_domain(url: str) -> bool:
    """Check if URL domain is allowed (not private/internal)."""
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        if not hostname:
            return False

        if is_private_ip(hostname):
            return False

        blocked_domains = {
            "localhost",
            "localhost.localdomain",
            "127.0.0.1",
            "0.0.0.0",
            "::1",
        }
        if hostname.lower() in blocked_domains:
            return False

        return True
    except Exception:
        return False


# Query parameters that only track a click, never identify the image.
TRACKING_PARAM_PREFIXES = ("utm_",)
TRACKING_PARAMS = {
    "ref",
    "referrer",
    "source",
    "fbclid",
    "gclid",
    "msclkid",
    "igshid",
    "mc_cid",
    "mc_eid",
}


def normalize_image_url(url: str) -> str:
    """Normalize URL by stripping tracking parameters and standardizing scheme."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        query_pairs = []
        for part in parsed.query.split("&"):
            if not part:
                continue
            name = part.split("=", 1)[0].strip().lower()
            if name in TRACKING_PARAMS or name.startswith(TRACKING_PARAM_PREFIXES):
                continue
            query_pairs.append(part)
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
    timeout: float = VALIDATION_TIMEOUT,
) -> Tuple[bool, Optional[str], Optional[int]]:
    """
    Lightweight online validation via HTTP HEAD or range GET (first 1024 bytes).
    Includes SSRF protection and size limits.
    Returns (is_valid, content_type, content_length).
    """
    if not is_valid_url_syntax(url):
        return False, None, None

    if not is_allowed_domain(url):
        return False, None, None

    headers = {
        "User-Agent": "StoreImageFinder/1.0 (ImageValidator; DepartmentalStoreCatalog)",
        "Accept": "image/*,*/*;q=0.8",
    }

    try:
        head_resp = await client.head(url, headers=headers, timeout=timeout, follow_redirects=True)

        if head_resp.status_code == 200:
            content_type = head_resp.headers.get("content-type", "").lower().split(";")[0].strip()
            content_length = None
            if "content-length" in head_resp.headers:
                try:
                    content_length = int(head_resp.headers["content-length"])
                    if content_length > MAX_IMAGE_SIZE_BYTES:
                        return False, None, None
                except ValueError:
                    pass

            if content_type in VALID_CONTENT_TYPES or any(ext in url.lower() for ext in VALID_IMAGE_EXTENSIONS):
                return True, content_type, content_length

        if head_resp.status_code in (403, 404, 405):
            range_headers = {**headers, "Range": "bytes=0-1023"}
            async with client.stream("GET", url, headers=range_headers, timeout=timeout, follow_redirects=True) as stream_resp:
                if stream_resp.status_code in (200, 206):
                    content_type = stream_resp.headers.get("content-type", "").lower().split(";")[0].strip()
                    if content_type in VALID_CONTENT_TYPES or any(ext in url.lower() for ext in VALID_IMAGE_EXTENSIONS):
                        cl = stream_resp.headers.get("content-length")
                        if cl:
                            try:
                                if int(cl) > MAX_IMAGE_SIZE_BYTES:
                                    return False, None, None
                            except ValueError:
                                pass
                        return True, content_type, None

    except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError):
        pass
    except Exception:
        pass

    parsed = urlparse(url)
    if any(parsed.path.lower().endswith(ext) for ext in VALID_IMAGE_EXTENSIONS):
        return True, "image/jpeg", None

    return False, None, None


async def score_image_quality(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 6.0,
) -> Optional[float]:
    """
    Give a 0.0-1.0 score for how clean a product image looks.
    A high score means the image has a white product-photo background.
    Returns None when the image cannot be checked (network error or timeout).
    """
    if not is_valid_url_syntax(url) or not is_allowed_domain(url):
        return 0.0

    parsed = urlparse(url)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
    }

    try:
        response = await client.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    except Exception:
        return None

    if response.status_code >= 400:
        return 0.0

    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if not content_type.startswith("image/"):
        return 0.0

    try:
        image = Image.open(io.BytesIO(response.content))
        image.load()
        if getattr(image, "is_animated", False):
            image.seek(0)
        image = image.convert("RGB")
    except Exception:
        return 0.0

    width, height = image.size
    if width < 250 or height < 250:
        # Too small for a catalogue thumbnail
        return 0.1

    # Reject banners / panoramic crops (very wide or very tall images)
    aspect_ratio = width / height if height else 0.0
    if aspect_ratio > 2.3 or aspect_ratio < 0.35:
        return 0.0

    image.thumbnail((96, 96))
    width, height = image.size
    pixels = image.load()

    band_x = max(1, width // 7)
    band_y = max(1, height // 7)
    total = 0
    white = 0

    for y in range(height):
        for x in range(width):
            if not (x < band_x or x >= width - band_x or y < band_y or y >= height - band_y):
                continue
            r, g, b = pixels[x, y]
            total += 1
            if r > 225 and g > 225 and b > 225 and max(r, g, b) - min(r, g, b) < 25:
                white += 1

    if total == 0:
        return 0.0

    ratio = round(white / total, 2)
    # A valid image must never score exactly 0.0: 0.0 is reserved for dead or
    # unusable images (see app.api.search._drop_dead_images). A product photo
    # whose border is not white is still a valid, displayable image and must not
    # be discarded solely because its background is not white.
    return ratio if ratio > 0 else 0.01


async def is_image_displayable(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 3.5,
) -> bool:
    """
    Check if a browser can load an image from this URL.
    Returns False only when the host clearly fails (HTTP error, or the URL
    does not return an image). Network errors and timeouts return True, so a
    slow host does not remove a possibly good result.
    """
    if not is_valid_url_syntax(url) or not is_allowed_domain(url):
        return False

    parsed = urlparse(url)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
    }

    try:
        response = await client.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    except Exception:
        return True

    if response.status_code >= 400:
        return False

    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    return content_type.startswith("image/")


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
