"""Manufacturer-first product image discovery (Stage 3.67).

Discovers genuine manufacturer-hosted product images from official brand
websites, complementing search-provider results. NOT a production provider:
this is a catalog/discovery utility used by scripts and the cache warmer
ecosystem. It never fabricates metadata — missing fields stay missing.

Supported source kinds:
- ``shopify_json``: public ``/products.json`` endpoint (variant-level images
  with exact pack sizes, e.g. aachifoods.com).
- ``html_scan``: polite fetch of product/brand pages + image-URL extraction
  (og:image, JSON-LD, <img>, CDN URLs embedded in JS blobs).

All fetches are sequential, delayed, robots.txt-aware, and never bypass
auth, paywalls, or bot protection. Blocked/absent sources yield empty
results — callers must treat that as "no data", not an error.
"""

import json
import logging
import re
import time
import urllib.parse
import urllib.robotparser
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional

import requests

logger = logging.getLogger("store_image_finder.services.manufacturer_discovery")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
DEFAULT_DELAY = 1.0
IMG_EXT = re.compile(r"\.(png|jpe?g|webp|avif)(\?|#|$)", re.I)
SKIP_PAT = re.compile(
    r"(logo|icon|sprite|favicon|btn|button|arrow|pixel|spacer|placeholder|"
    r"loading|avatar|social|flag|rating|certif|iso-|payment|whatsapp|"
    r"app-store|play-store|thumbnail_|/small_|/medium_)", re.I)

# Per-domain source registry. ``kind`` selects the discovery strategy.
# Add entries only for verified official manufacturer domains.
MANUFACTURER_SOURCES: List[Dict[str, Any]] = [
    {
        "company": "Aachi Masala Foods",
        "domain": "aachifoods.com",
        "kind": "shopify_json",
        "products_endpoint": "https://aachifoods.com/products.json",
        # Shopify caps limit at 250; a single page avoids pagination drift.
        "page_size": 250,
        "max_pages": 2,
    },
    {
        "company": "Sakthi Masala",
        "domain": "sakthimasala.com",
        "kind": "html_scan",
        "pages": [
            "https://www.sakthimasala.com/sakthimasala_products.php",
        ],
    },
    {
        "company": "Parle Products",
        "domain": "parleproducts.com",
        "kind": "html_scan",
        "pages": [
            "https://parleproducts.com/brands/parle-g",
            "https://parleproducts.com/brands/monaco",
            "https://www.parleproducts.com/brands/parle-krack-jack",
            "https://parleproducts.com/parle-platina-range/parle-hide-and-seek/32",
        ],
        # NOTE: prdsmallimage packshots live under /Uploads/ which robots.txt
        # disallows — extractor must not fetch those paths.
    },
    {
        "company": "Britannia Industries",
        "domain": "britannia.co.in",
        "kind": "html_scan",
        "pages": [
            "https://www.britannia.co.in/product/good-day",
            "https://www.britannia.co.in/product/marie",
            "https://www.britannia.co.in/product/tiger",
            "https://www.britannia.co.in/product/bourbon",
        ],
        # Product packshots served from media.britannia.co.in CDN.
    },
    {
        "company": "ITC Sunfeast (Dark Fantasy)",
        "domain": "darkfantasycreations.com",
        "kind": "html_scan",
        "pages": [
            "https://darkfantasycreations.com/our-products.html",
            "https://darkfantasycreations.com/our-products/more/bourbon.html",
            "https://darkfantasycreations.com/our-products/desserts/choco-chunks.html",
        ],
    },
]


# ---------------------------------------------------------------- robots

_ROBOTS_CACHE: Dict[str, Any] = {}


def _robots_for(netloc: str, scheme: str):
    """Cached RobotFileParser per origin (one robots.txt fetch per host)."""
    key = f"{scheme}://{netloc}"
    if key not in _ROBOTS_CACHE:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(f"{key}/robots.txt")
        try:
            rp.read()
        except Exception:
            pass
        _ROBOTS_CACHE[key] = rp if rp.entries else None
    return _ROBOTS_CACHE[key]


def robots_allows(url: str, ua: str = DEFAULT_UA) -> bool:
    """True when robots.txt permits fetching ``url``. Unreachable or empty
    robots files are treated as allowed (logged); explicit disallows win."""
    p = urllib.parse.urlparse(url)
    rp = _robots_for(p.netloc, p.scheme)
    if rp is None:
        return True
    return rp.can_fetch(ua, url)


# ---------------------------------------------------------------- parsing

class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.imgs: List[tuple] = []
        self.ld_images: List[str] = []
        self.og_image: Optional[str] = None
        self.title: Optional[str] = None
        self._in_title = False
        self._script_type = None
        self._script_buf: List[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "img":
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or ""
            if src:
                self.imgs.append((src, a.get("alt") or "", a.get("class") or ""))
        elif tag == "meta":
            prop = (a.get("property") or a.get("name") or "").lower()
            if prop == "og:image" and a.get("content"):
                self.og_image = a["content"]
        elif tag == "script":
            self._script_type = a.get("type") or ""
            self._script_buf = []
            if "ld+json" in self._script_type:
                self._script_type = "ld+json"

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._script_buf:
            if self._script_type == "ld+json":
                try:
                    self._collect_ld(json.loads("".join(self._script_buf)))
                except Exception:
                    pass
            self._script_buf = []
            self._script_type = None

    def handle_data(self, data):
        if self._in_title:
            self.title = (self.title or "") + data
        if self._script_type:
            self._script_buf.append(data)

    def _collect_ld(self, node):
        if isinstance(node, list):
            for n in node:
                self._collect_ld(n)
            return
        if not isinstance(node, dict):
            return
        for key in ("image", "logo"):
            v = node.get(key)
            if isinstance(v, str):
                self.ld_images.append(v)
            elif isinstance(v, list):
                self.ld_images += [x for x in v if isinstance(x, str)]
            elif isinstance(v, dict):
                u = v.get("url") or v.get("contentUrl")
                if u:
                    self.ld_images.append(u)
        for v in node.values():
            if isinstance(v, (dict, list)):
                self._collect_ld(v)


def _absolutize(base: str, src: str) -> str:
    return urllib.parse.urljoin(base, src.strip())


def _is_denied_by_robots(url: str) -> bool:
    """Check a candidate image URL against its own host's robots.txt.
    Parle packshots live under a disallowed /Uploads/ path; CDN assets on
    other hosts are checked independently."""
    return not robots_allows(url)


def extract_page_images(html: str, base_url: str,
                        respect_robots: bool = True) -> List[Dict[str, str]]:
    """Extract candidate image URLs from one HTML document.

    Returns dicts: {url, kind, alt, class}. Filters to image extensions,
    drops obvious UI assets, and (when respect_robots) drops URLs whose
    host/path robots.txt disallows.
    """
    parser = _PageParser()
    try:
        parser.feed(html)
    except Exception:
        pass

    seen = set()
    out = []

    def add(src, kind, alt="", cls=""):
        if not src or src.startswith("data:"):
            return
        # AEM sites embed selector suffixes like image.coreimg{.width}.png —
        # strip them so the extension check and downstream fetches work.
        u = re.sub(r"\{[^}]*\}", "",
                   _absolutize(base_url, src)).rstrip("/.")
        if u in seen:
            return
        seen.add(u)
        out.append({"url": u, "kind": kind, "alt": (alt or "")[:160],
                    "class": (cls or "")[:120]})

    if parser.og_image:
        add(parser.og_image, "og:image")
    for u in parser.ld_images:
        add(u, "jsonld")
    for src, alt, cls in parser.imgs:
        add(src, "img", alt, cls)

    # Raw scan always runs: JS-heavy manufacturer sites (Next.js data blobs,
    # AEM coreimg assets, relative asset paths) hide product images outside
    # <img> tags. Dedup via `seen` keeps overlap cheap.
    raw = html.replace("\\/", "/")
    for m in re.finditer(r'https?://[^\s"\'<>\\]+', raw):
        u = m.group(0).rstrip("\\,;)")
        if IMG_EXT.search(urllib.parse.urlparse(u).path):
            add(u, "html_raw")
    for m in re.finditer(
            r'["\'](/[^"\']+\.(?:png|jpe?g|webp|avif))["\']', raw, re.I):
        add(m.group(1), "html_raw")
    # Quoted relative asset paths (e.g. assets/images/products/x.png).
    for m in re.finditer(
            r'["\']([A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:png|jpe?g|webp|avif))["\']',
            raw, re.I):
        add(m.group(1), "html_raw")

    result = []
    for c in out:
        path = urllib.parse.urlparse(c["url"]).path
        if not IMG_EXT.search(path) or SKIP_PAT.search(c["url"]):
            continue
        if respect_robots and _is_denied_by_robots(c["url"]):
            logger.debug("robots-disallowed image skipped: %s", c["url"])
            continue
        result.append(c)
    return result


# ------------------------------------------------------------- strategies

def _fetch(session: requests.Session, url: str, timeout: int = 25) -> Optional[str]:
    try:
        r = session.get(url, timeout=timeout,
                        headers={"User-Agent": DEFAULT_UA,
                                 "Accept-Language": "en-US,en;q=0.9"})
        r.raise_for_status()
        return r.text
    except Exception as e:
        logger.info("fetch failed %s: %s", url, e)
        return None


def discover_shopify(source: Dict[str, Any],
                     session: Optional[requests.Session] = None,
                     delay: float = DEFAULT_DELAY) -> List[Dict[str, Any]]:
    """Shopify ``/products.json`` discovery: title, per-variant image URLs
    and exact pack sizes. Public endpoint; respects robots + pagination."""
    session = session or requests.Session()
    endpoint = source["products_endpoint"]
    results: List[Dict[str, Any]] = []
    page = 1
    max_pages = int(source.get("max_pages", 5))
    # Shopify products.json caps limit at 250 per request.
    page_size = min(int(source.get("page_size", 50)), 250)

    while page <= max_pages:
        sep = "&" if "?" in endpoint else "?"
        url = f"{endpoint}{sep}limit={page_size}&page={page}"
        if not robots_allows(url):
            logger.info("robots disallow: %s", url)
            break
        html = _fetch(session, url)
        if html is None:
            break
        try:
            products = json.loads(html).get("products", [])
        except Exception:
            break
        if not products:
            break
        for p in products:
            title = p.get("title", "")
            handle = p.get("handle", "")
            for img in p.get("images", []):
                src = img.get("src")
                if not src:
                    continue
                results.append({
                    "title": title,
                    "handle": handle,
                    "image_url": src,
                    "source_url": f"https://{source['domain']}/products/{handle}",
                    "variant_sizes": [v.get("title") for v in p.get("variants", [])],
                    "company": source["company"],
                    "provenance": "manufacturer_official",
                })
        if len(products) < page_size:
            break
        page += 1
        time.sleep(delay)
    return results


def discover_html_scan(source: Dict[str, Any],
                       session: Optional[requests.Session] = None,
                       delay: float = DEFAULT_DELAY) -> List[Dict[str, Any]]:
    """Fetch configured product/brand pages and extract image candidates."""
    session = session or requests.Session()
    results: List[Dict[str, Any]] = []
    for i, page_url in enumerate(source.get("pages", [])):
        if i:
            time.sleep(delay)
        if not robots_allows(page_url):
            logger.info("robots disallow page: %s", page_url)
            continue
        html = _fetch(session, page_url)
        if html is None:
            continue
        final = page_url
        title = ""
        try:
            m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:200] if m else ""
        except Exception:
            pass
        for c in extract_page_images(html, final):
            results.append({
                "title": title,
                "image_url": c["url"],
                "source_url": final,
                "img_kind": c["kind"],
                "alt": c["alt"],
                "company": source["company"],
                "provenance": "manufacturer_official",
            })
    return results


def discover_source(source: Dict[str, Any],
                    session: Optional[requests.Session] = None,
                    delay: float = DEFAULT_DELAY) -> List[Dict[str, Any]]:
    """Dispatch on source kind. Returns [] on any failure — never raises."""
    try:
        kind = source.get("kind")
        if kind == "shopify_json":
            return discover_shopify(source, session, delay)
        if kind == "html_scan":
            return discover_html_scan(source, session, delay)
        logger.warning("unknown source kind: %s", kind)
        return []
    except Exception as e:
        logger.warning("discovery failed for %s: %s",
                       source.get("domain"), e)
        return []


def iter_sources(sources: Optional[Iterable[Dict[str, Any]]] = None
                 ) -> Iterable[Dict[str, Any]]:
    return sources if sources is not None else MANUFACTURER_SOURCES
