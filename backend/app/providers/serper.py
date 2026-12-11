"""Serper Google Images provider (optional, disabled by default).

Free-trial API (https://serper.dev): POST /images with X-API-KEY. The
advertised 2,500 free queries are a finite trial allowance, NOT a monthly
quota - SERPER_MAX_QUERIES_PER_RUN caps calls per process and the provider
returns empty once the budget is spent. No auto top-ups, no billing.

Enable with SERPER_ENABLED=true + SERPER_API_KEY. DDGS remains primary;
this provider joins the concurrent batch only when explicitly enabled.
"""

import logging
import os
from typing import List, Optional

import httpx

from app.providers.base import (
    BaseImageProvider,
    ProviderHTTPError,
    ProviderRateLimitError,
    retry_after_seconds,
)
from app.services.query_processor import ProcessedQuery, build_provider_query
from app.services.telemetry import log_search_event, query_label, sanitize_query_text

logger = logging.getLogger("store_image_finder.providers.serper")

SERPER_ENDPOINT = "https://google.serper.dev/images"


def serper_configured() -> bool:
    """True only when explicitly enabled AND a key is present."""
    enabled = os.getenv("SERPER_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )
    return enabled and bool(os.getenv("SERPER_API_KEY", "").strip())


class SerperImageProvider(BaseImageProvider):
    """Google Images via Serper.dev. Optional finite-budget provider."""

    name = "Serper Images"

    def __init__(
        self,
        api_key: Optional[str] = None,
        user_agent: Optional[str] = None,
        timeout: Optional[float] = None,
        max_queries: Optional[int] = None,
    ):
        super().__init__(
            user_agent=user_agent,
            timeout=timeout or float(os.getenv("SERPER_TIMEOUT_SECONDS", "10")),
        )
        self.api_key = (api_key or os.getenv("SERPER_API_KEY", "")).strip()
        self._max_queries = (
            max_queries
            if max_queries is not None
            else int(os.getenv("SERPER_MAX_QUERIES_PER_RUN", "50"))
        )
        self._queries_used = 0

    @property
    def is_available(self) -> bool:
        return serper_configured() and bool(self.api_key)

    @property
    def budget_exhausted(self) -> bool:
        return self._queries_used >= self._max_queries

    def supports_category(self, category: str, is_fresh_produce: bool = False) -> bool:
        return True

    async def search(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
    ) -> List[dict]:
        if not self.is_available:
            logger.debug("Serper Images: disabled or no API key, skipping")
            return []
        if self.budget_exhausted:
            logger.warning(
                "Serper Images: per-run query budget exhausted (%d), skipping",
                self._max_queries,
            )
            log_search_event(
                "provider_skipped",
                query=query,
                provider=self.name,
                reason="budget_exhausted",
            )
            return []

        # Same query-expansion policy as DDGS: product-photo phrasing for
        # branded/produce queries, plain query otherwise.
        if query_info.unbranded_only and query_info.cleaned_terms:
            search_query = f"{query_info.cleaned_terms} product photo isolated white background"
        elif query_info.is_fresh_produce:
            search_query = f"{query} fresh produce white background photo"
        elif query_info.brand:
            search_query = build_provider_query(
                query, query_info, "official product image white background"
            )
        else:
            search_query = f"{query} official product packshot white background"

        self._queries_used += 1
        logger.info(
            "Serper Images: searching %s (query %d/%d)",
            query_label(search_query), self._queries_used, self._max_queries,
        )

        payload = {
            "q": search_query,
            "gl": "in",   # India targeting
            "hl": "en",
            "page": 1,
        }
        headers = {
            "X-API-KEY": self.api_key,
            "Content-Type": "application/json",
        }

        try:
            response = await client.post(
                SERPER_ENDPOINT,
                json=payload,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException:
            logger.warning("Serper Images: request timeout after %.0fs", self.timeout)
            return []
        except Exception as e:
            logger.warning(
                "Serper Images search failed: %s",
                sanitize_query_text(e, search_query, query),
            )
            return []

        if response.status_code == 429:
            raise ProviderRateLimitError(
                "Serper rate limited (HTTP 429)",
                status_code=429,
                retry_after=retry_after_seconds(response),
            )
        if response.status_code >= 500:
            raise ProviderHTTPError(
                f"Serper server error (HTTP {response.status_code})",
                status_code=response.status_code,
            )
        if response.status_code != 200:
            logger.warning("Serper Images: HTTP %d", response.status_code)
            return []

        try:
            data = response.json()
        except Exception:
            logger.warning("Serper Images: malformed JSON response")
            return []

        # Success/failure telemetry (provider_result/provider_skipped with
        # latency and error_kind) is emitted by the search manager.
        return self._normalize(data, search_query, limit * 2)

    @staticmethod
    def _normalize(data: dict, fallback_title: str, max_results: int) -> List[dict]:
        """Defensive parsing of the Serper images response."""
        out: List[dict] = []
        seen = set()
        images = data.get("images")
        if not isinstance(images, list):
            return out
        for item in images:
            if not isinstance(item, dict):
                continue
            img_url = item.get("imageUrl") or ""
            if not img_url or img_url in seen:
                continue
            seen.add(img_url)
            title = item.get("title") or fallback_title
            out.append({
                "product_name": title[:60] if len(title) > 60 else title,
                "brand": None,
                "category": "General",
                "image_url": img_url,
                "thumbnail_url": item.get("thumbnailUrl") or img_url,
                "source": SerperImageProvider.name,
                "source_url": item.get("link") or "",
                "license": "Serper Images (Check site for usage rights)",
                "creator": None,
                "is_unbranded": True,
            })
            if len(out) >= max_results:
                break
        return out
