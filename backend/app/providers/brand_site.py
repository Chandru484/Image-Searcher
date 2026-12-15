"""Stage 3.76 — Configurable official brand-site image provider (default OFF).

Fetches product pages from official brand domains listed in
backend/app/config/brand_sites.json, extracting og:image and JSON-LD Product
images while respecting robots.txt, rate limits, caching, and timeouts.
Feature-flagged via BRAND_SITE_ENABLED=false by default.
"""

import asyncio
import json
import logging
import os
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app.providers.base import BaseImageProvider
from app.services.image_validator import is_valid_url_syntax
from app.services.query_processor import ProcessedQuery, normalize_text

logger = logging.getLogger("store_image_finder.providers.brand_site")

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parents[1] / "config" / "brand_sites.json"


def brand_site_configured() -> bool:
    return os.getenv("BRAND_SITE_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


class _ProductPageParser(HTMLParser):
    """Lightweight HTML parser for og:image, title, and JSON-LD Product blocks."""

    def __init__(self) -> None:
        super().__init__()
        self.og_images: List[str] = []
        self.og_title: str = ""
        self.page_title: str = ""
        self._in_title = False
        self._in_ld_json = False
        self._ld_chunks: List[str] = []
        self.ld_json_blocks: List[Any] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "").strip()
            if prop in ("og:image", "og:image:secure_url") and content:
                self.og_images.append(content)
            elif prop == "og:title" and content and not self.og_title:
                self.og_title = content
        elif t == "title":
            self._in_title = True
        elif t == "script" and "ld+json" in attr_map.get("type", "").lower():
            self._in_ld_json = True
            self._ld_chunks = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "script" and self._in_ld_json:
            self._in_ld_json = False
            raw = "".join(self._ld_chunks).strip()
            if raw:
                try:
                    self.ld_json_blocks.append(json.loads(raw))
                except Exception:
                    pass

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.page_title += data
        elif self._in_ld_json:
            self._ld_chunks.append(data)


def extract_product_images_from_html(html: str, base_url: str, brand_name: str) -> List[Dict[str, Any]]:
    """Extract JSON-LD Product images and og:image fallbacks from HTML."""
    parser = _ProductPageParser()
    try:
        parser.feed(html or "")
    except Exception:
        return []

    results: List[Dict[str, Any]] = []
    seen = set()
    fallback_title = (parser.og_title or parser.page_title or brand_name).strip()

    def _add(img_url: str, title: str) -> None:
        abs_url = urljoin(base_url, img_url.strip())
        if not abs_url or abs_url in seen or not is_valid_url_syntax(abs_url):
            return
        seen.add(abs_url)
        results.append({
            "product_name": (title or fallback_title)[:160],
            "brand": brand_name,
            "category": "General",
            "image_url": abs_url,
            "thumbnail_url": abs_url,
            "source": "Brand Site",
            "source_url": base_url,
            "license": "Official Brand Website (Verify commercial rights)",
            "creator": brand_name,
            "is_unbranded": False,
        })

    def _walk_ld(node: Any) -> None:
        if isinstance(node, list):
            for child in node:
                _walk_ld(child)
        elif isinstance(node, dict):
            ntype = str(node.get("@type") or "").lower()
            if "product" in ntype:
                name = str(node.get("name") or fallback_title).strip()
                imgs = node.get("image")
                if isinstance(imgs, str):
                    _add(imgs, name)
                elif isinstance(imgs, list):
                    for im in imgs:
                        if isinstance(im, str):
                            _add(im, name)
                        elif isinstance(im, dict) and im.get("url"):
                            _add(str(im["url"]), name)
                elif isinstance(imgs, dict) and imgs.get("url"):
                    _add(str(imgs["url"]), name)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _walk_ld(v)

    for blk in parser.ld_json_blocks:
        _walk_ld(blk)
    for og in parser.og_images:
        _add(og, fallback_title)

    return results


class BrandSiteImageProvider(BaseImageProvider):
    """Official brand-site provider backed by config JSON registry."""

    name = "Brand Site"

    def __init__(
        self,
        registry_path: Optional[Path] = None,
        user_agent: Optional[str] = None,
        timeout: float = 8.0,
    ):
        super().__init__(
            user_agent=user_agent or "StoreImageFinder/1.0 (+https://storeimage-finder-api.onrender.com)",
            timeout=timeout,
        )
        self.registry_path = Path(registry_path) if registry_path else DEFAULT_REGISTRY_PATH
        self._registry = self._load_registry()
        self._robots_cache: Dict[str, Tuple[float, RobotFileParser]] = {}
        self._page_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._domain_last_call: Dict[str, float] = {}
        self._min_interval = float(os.getenv("BRAND_SITE_MIN_INTERVAL", "1.0"))
        self._cache_ttl = float(os.getenv("BRAND_SITE_CACHE_TTL", "1800"))

    def _load_registry(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            return data.get("brands", {})
        except Exception as e:
            logger.warning("Could not load brand_sites registry (%s): %s", self.registry_path, e)
            return {}

    @property
    def is_available(self) -> bool:
        return brand_site_configured() and bool(self._registry)

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        return not is_fresh_produce

    def _match_brand_entry(self, query_info: ProcessedQuery) -> Optional[Dict[str, Any]]:
        q_brand = normalize_text(query_info.brand or "")
        q_norm = query_info.normalized_query
        for key, entry in self._registry.items():
            canon = normalize_text(entry.get("canonical_brand", key))
            aliases = [normalize_text(a) for a in entry.get("aliases", [])]
            if q_brand and (q_brand == canon or q_brand in aliases or canon in q_brand):
                return entry
            if any(a and a in q_norm for a in aliases) or (canon and canon in q_norm):
                return entry
        return None

    async def _is_allowed_by_robots(self, client: httpx.AsyncClient, url: str) -> bool:
        parsed = urlparse(url)
        domain = f"{parsed.scheme}://{parsed.netloc}"
        now = time.time()
        cached = self._robots_cache.get(domain)
        if cached and now - cached[0] < self._cache_ttl:
            return cached[1].can_fetch(self.user_agent, url)

        rp = RobotFileParser()
        robots_url = f"{domain}/robots.txt"
        try:
            resp = await client.get(robots_url, headers={"User-Agent": self.user_agent}, timeout=4.0, follow_redirects=True)
            if resp.status_code == 200:
                rp.parse(resp.text.splitlines())
            else:
                rp.allow_all = True
        except Exception:
            rp.allow_all = True
        self._robots_cache[domain] = (now, rp)
        return rp.can_fetch(self.user_agent, url)

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        entry = self._match_brand_entry(query_info)
        if not entry:
            return []

        brand_name = entry.get("canonical_brand") or (query_info.brand or "Brand")
        seed_urls = entry.get("seed_urls", [])[:3]
        collected: List[Dict[str, Any]] = []

        for url in seed_urls:
            now = time.time()
            cached = self._page_cache.get(url)
            if cached and now - cached[0] < self._cache_ttl:
                collected.extend(cached[1])
                continue

            if not await self._is_allowed_by_robots(client, url):
                logger.info("BrandSite skipped %s (disallowed by robots.txt)", url)
                continue

            domain = urlparse(url).netloc
            elapsed = time.time() - self._domain_last_call.get(domain, 0.0)
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._domain_last_call[domain] = time.time()

            try:
                resp = await client.get(
                    url,
                    headers={"User-Agent": self.user_agent},
                    timeout=self.timeout,
                    follow_redirects=True,
                )
                if resp.status_code != 200:
                    continue
                items = extract_product_images_from_html(resp.text, str(resp.url), brand_name)
                self._page_cache[url] = (time.time(), items)
                collected.extend(items)
            except Exception as e:
                logger.debug("BrandSite fetch failed for %s: %s", url, type(e).__name__)
                continue

        return collected[: max(limit * 2, 10)]
