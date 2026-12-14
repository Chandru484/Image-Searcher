"""Optional self-hosted SearXNG image search provider (disabled by default).

Enable with SEARXNG_ENABLED=true and SEARXNG_URL=http://127.0.0.1:8889.
Normal searches never depend on SearXNG availability; when disabled (default),
the frozen production provider order is unchanged.
"""

import asyncio
import logging
import os
import time
from typing import List, Optional

import httpx

from app.providers.base import (
    BaseImageProvider,
    ProviderHTTPError,
    ProviderRateLimitError,
    retry_after_seconds,
)
from app.services.image_validator import is_valid_url_syntax
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import log_search_event, query_label, sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.searxng")


def searxng_configured() -> bool:
    """True only when SEARXNG_ENABLED=true and SEARXNG_URL is set."""
    enabled = os.getenv("SEARXNG_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )
    return enabled and bool(os.getenv("SEARXNG_URL", "").strip())


class SearXNGImageProvider(BaseImageProvider):
    """Self-hosted SearXNG JSON image search provider (optional)."""

    name = "SearXNG Images"

    def __init__(
        self,
        base_url: Optional[str] = None,
        user_agent: Optional[str] = None,
        timeout: Optional[float] = None,
        validate_downloads: bool = True,
    ):
        super().__init__(
            user_agent=user_agent,
            timeout=timeout or float(os.getenv("SEARXNG_TIMEOUT_SECONDS", "15")),
        )
        raw_url = (base_url if base_url is not None else os.getenv("SEARXNG_URL", "")).strip()
        self.base_url = raw_url.rstrip("/")
        self.validate_downloads = validate_downloads
        self._last_call_time: float = 0.0
        self._min_interval = float(os.getenv("SEARXNG_MIN_INTERVAL", "0.5"))

    @property
    def is_available(self) -> bool:
        return bool(self.base_url)

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        return True

    async def _validate_image_content(self, client: httpx.AsyncClient, url: str) -> bool:
        """Verify the candidate URL actually serves downloadable image bytes."""
        try:
            resp = await client.get(
                url,
                headers={"User-Agent": self.user_agent},
                timeout=6.0,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                return False
            ctype = (resp.headers.get("content-type") or "").lower()
            if "image/" in ctype:
                return len(resp.content) > 0
            return False
        except Exception:
            return False

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        if not self.is_available:
            return []

        if query_info.unbranded_only and query_info.cleaned_terms:
            search_query = f"{query_info.cleaned_terms} product photo white background"
        elif query_info.is_fresh_produce:
            search_query = f"{query} fresh produce white background photo"
        elif query_info.brand:
            search_query = build_provider_query(
                query, query_info, "official product image white background"
            )
        else:
            search_query = f"{query} official product packshot white background"

        elapsed = time.time() - self._last_call_time
        if elapsed < self._min_interval:
            await asyncio.sleep(self._min_interval - elapsed)
        self._last_call_time = time.time()

        endpoint = f"{self.base_url}/search"
        params = {
            "q": search_query,
            "categories": "images",
            "format": "json",
        }
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

        t0 = time.perf_counter()
        try:
            resp = await client.get(
                endpoint,
                params=params,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as e:
            logger.warning("SearXNG request timeout for %s", query_label(query))
            raise ProviderHTTPError(f"SearXNG timeout: {type(e).__name__}", status_code=None) from e
        except httpx.RequestError as e:
            logger.warning("SearXNG connection error: %s", sanitize_query_text(e, search_query, query))
            raise ProviderHTTPError(f"SearXNG connection error: {type(e).__name__}", status_code=None) from e

        if resp.status_code == 429:
            ra = retry_after_seconds(resp, default=30.0)
            raise ProviderRateLimitError("SearXNG HTTP 429", status_code=429, retry_after=ra)
        if resp.status_code >= 400:
            raise ProviderHTTPError(f"SearXNG HTTP {resp.status_code}", status_code=resp.status_code)

        data = resp.json()
        raw_items = data.get("results") or []
        max_candidates = min(max(limit * 3, 15), 30)

        parsed: List[dict] = []
        seen_urls = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            img_url = (item.get("img_src") or "").strip()
            thumb_url = (item.get("thumbnail_src") or "").strip() or img_url
            source_url = (item.get("url") or "").strip() or None
            title = (item.get("title") or query).strip()
            engines = item.get("engines") or ([item["engine"]] if item.get("engine") else [])
            creator = (item.get("author") or "").strip() or (
                "+".join(engines) if engines else "SearXNG"
            )

            if not img_url or img_url in seen_urls or not is_valid_url_syntax(img_url):
                continue
            seen_urls.add(img_url)

            parsed.append({
                "product_name": title[:80] if len(title) > 80 else title,
                "brand": None,
                "category": query_info.category or "General",
                "image_url": img_url,
                "thumbnail_url": thumb_url if is_valid_url_syntax(thumb_url) else img_url,
                "source": self.name,
                "source_url": source_url,
                "license": "Web Image (Verify commercial rights)",
                "creator": creator,
                "is_unbranded": bool(query_info.is_fresh_produce or query_info.unbranded_only),
            })
            if len(parsed) >= max_candidates:
                break

        if self.validate_downloads and parsed:
            checks = await asyncio.gather(
                *[self._validate_image_content(client, item["image_url"]) for item in parsed]
            )
            validated = [item for item, ok in zip(parsed, checks) if ok]
        else:
            validated = parsed

        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        log_search_event(
            "searxng_image_results",
            query=query,
            raw_result_count=len(raw_items),
            valid_image_count=len(parsed),
            accepted_download_count=len(validated),
            latency_ms=latency_ms,
            provider_success=True,
        )
        return validated
