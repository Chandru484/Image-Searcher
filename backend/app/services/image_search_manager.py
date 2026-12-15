import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.providers.base import BaseImageProvider
from app.providers.openfoodfacts import OpenFoodFactsProvider
from app.providers.openbeautyfacts import OpenBeautyFactsProvider
from app.providers.openproductsfacts import OpenProductsFactsProvider
from app.providers.openverse import OpenverseProvider
from app.providers.ddgs import DDGSImageProvider
from app.providers.brand_site import BrandSiteImageProvider, brand_site_configured
from app.providers.searxng import SearXNGImageProvider, searxng_configured
from app.providers.tavily import TavilyImageProvider
from app.providers.serper import SerperImageProvider, serper_configured
from app.providers.ai_manager import AIProviderManager as AIManager
from app.services.image_ranker import calculate_relevance
from app.services.image_validator import is_valid_url_syntax, normalize_image_url
from app.services.telemetry import log_search_event, query_label, sanitize_query_text
from app.thresholds import (
    MIN_RELEVANCE_THRESHOLD,
    SEARCH_TIMEOUT_SECONDS,
    is_relevant_score,
)
from app.services.query_processor import (
    ProcessedQuery,
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_FRUITS_VEGETABLES,
    CATEGORY_PERSONAL_CARE,
    CATEGORY_BABY_CARE,
    CATEGORY_HOUSEHOLD_PRODUCTS,
    CATEGORY_BEVERAGES_SNACKS,
    CATEGORY_FROZEN_RTE,
)

logger = logging.getLogger("store_image_finder.manager")

# Minimum free results before skipping paid providers (Tavily)
MIN_FREE_RESULTS = int(os.getenv("MIN_FREE_RESULTS", "3"))
# Tavily is disabled by default; enable explicitly.
TAVILY_ENABLED = os.getenv("TAVILY_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
TAVILY_MAX_CALLS_PER_SEARCH = int(os.getenv("TAVILY_MAX_CALLS_PER_SEARCH", "1"))
TAVILY_MAX_CALLS_PER_BATCH = int(os.getenv("TAVILY_MAX_CALLS_PER_BATCH", "5"))


@dataclass
class ProviderConfig:
    name: str
    provider: BaseImageProvider
    timeout: float = 10.0
    enabled: bool = True
    priority: int = 0


@dataclass
class SearchResult:
    images: List[Dict[str, Any]] = field(default_factory=list)
    provider_name: str = ""
    success: bool = True
    error: Optional[str] = None
    latency_ms: float = 0.0
    # Seconds the provider asked us to wait (Retry-After); 0 = no throttle.
    retry_after: float = 0.0
    # Machine-readable failure category for telemetry.
    error_kind: str = ""
    # Upstream HTTP status when the failure came from an HTTP response.
    status_code: Optional[int] = None


class ImageSearchManager:
    """
    Centralized manager for orchestrating multiple image search providers.
    Handles provider prioritization, timeouts, error isolation, and result aggregation.
    DDGS Images runs first because it is free and needs no API key. When DDGS
    produces at least one acceptable image (relevant, valid URL, deduplicated),
    fallback providers are skipped entirely: five is a maximum, not a target,
    and lower-quality results are never appended to fill empty slots. The fact
    providers, Openverse and Tavily run only when DDGS produces zero acceptable
    images. Tavily also requires TAVILY_ENABLED and remaining budget.
    """

    def __init__(self):
        self.providers: List[ProviderConfig] = []
        self.ai_manager: Optional[AIManager] = None
        # provider name -> loop-time until which the provider is throttled.
        # Set from Retry-After on HTTP 429 so a cooled-down provider is not
        # hammered on every search.
        self._provider_cooldowns: Dict[str, float] = {}
        self._init_providers()
        self._init_ai_manager()

    def _init_providers(self):
        """Initialize all available image providers with their configurations."""
        configs = [
            ProviderConfig(
                name="DDGS Images",
                provider=DDGSImageProvider(),
                timeout=10.0,
                enabled=True,
                priority=1,
            ),
            ProviderConfig(
                name="Open Food Facts",
                provider=OpenFoodFactsProvider(),
                timeout=10.0,
                enabled=True,
                priority=2,
            ),
            ProviderConfig(
                name="Open Beauty Facts",
                provider=OpenBeautyFactsProvider(),
                timeout=10.0,
                enabled=True,
                priority=3,
            ),
            ProviderConfig(
                name="Open Products Facts",
                provider=OpenProductsFactsProvider(),
                timeout=10.0,
                enabled=True,
                priority=4,
            ),
            ProviderConfig(
                name="Openverse",
                provider=OpenverseProvider(),
                timeout=15.0,
                enabled=os.getenv("OPENVERSE_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off"),
                priority=5,
            ),
            ProviderConfig(
                name="Tavily Images",
                provider=TavilyImageProvider(),
                timeout=10.0,
                enabled=True,
                priority=6,
            ),
        ]

        # Serper Google Images: optional finite-budget provider. Only joins
        # the batch when SERPER_ENABLED=true and SERPER_API_KEY is set, so
        # the default provider set and order are unchanged.
        if serper_configured():
            configs.append(
                ProviderConfig(
                    name="Serper Images",
                    provider=SerperImageProvider(),
                    timeout=float(os.getenv("SERPER_TIMEOUT_SECONDS", "10")),
                    enabled=True,
                    priority=1,  # same tier as DDGS; stable sort keeps DDGS first
                )
            )

        # SearXNG Images: optional self-hosted supplemental provider. Only joins
        # when SEARXNG_ENABLED=true and SEARXNG_URL is set, preserving the frozen
        # production provider order.
        if searxng_configured():
            configs.append(
                ProviderConfig(
                    name="SearXNG Images",
                    provider=SearXNGImageProvider(),
                    timeout=float(os.getenv("SEARXNG_TIMEOUT_SECONDS", "15")),
                    enabled=True,
                    priority=5,
                )
            )

        if brand_site_configured():
            configs.append(
                ProviderConfig(
                    name="Brand Site",
                    provider=BrandSiteImageProvider(),
                    timeout=float(os.getenv("BRAND_SITE_TIMEOUT_SECONDS", "10")),
                    enabled=True,
                    priority=5,
                )
            )

        self.providers = sorted(configs, key=lambda c: c.priority)

    def _init_ai_manager(self):
        """Initialize AI provider manager if enabled."""
        if os.getenv("AI_VERIFICATION_ENABLED", "false").lower() == "true":
            self.ai_manager = AIManager()
            if self.ai_manager.is_enabled:
                logger.info("AI verification enabled with providers: %s",
                    [p.name for p in self.ai_manager.get_available_providers()])
            else:
                logger.info("AI verification enabled but no providers configured")
                self.ai_manager = None
        else:
            logger.debug("AI verification disabled (set AI_VERIFICATION_ENABLED=true to enable)")

    def get_providers_for_category(
        self, query_info: ProcessedQuery, unbranded_only: bool = False
    ) -> List[ProviderConfig]:
        """
        Select providers based on category and search mode.
        Returns providers in priority order.
        """
        category = query_info.category
        is_fresh = query_info.is_fresh_produce

        if unbranded_only:
            primary = ["Openverse"]
            secondary = []
        elif is_fresh or category == CATEGORY_FRUITS_VEGETABLES:
            primary = ["Open Food Facts"]
            secondary = ["Openverse"]
        elif category == CATEGORY_BABY_CARE:
            primary = ["Open Beauty Facts", "Open Products Facts"]
            secondary = ["Open Food Facts", "Openverse"]
        elif category == CATEGORY_FROZEN_RTE:
            primary = ["Open Food Facts"]
            secondary = ["Open Products Facts", "Openverse"]
        elif category == CATEGORY_PERSONAL_CARE:
            primary = ["Open Beauty Facts", "Open Food Facts"]
            secondary = ["Openverse"]
        elif category == CATEGORY_HOUSEHOLD_PRODUCTS:
            primary = ["Open Products Facts", "Open Food Facts"]
            secondary = ["Openverse"]
        elif category in (CATEGORY_PACKAGED_GROCERIES, CATEGORY_BEVERAGES_SNACKS):
            primary = ["Open Food Facts"]
            secondary = ["Openverse"]
        else:
            primary = ["Open Food Facts"]
            secondary = ["Open Beauty Facts", "Open Products Facts", "Openverse"]

        ordered_names = ["DDGS Images"] + primary + secondary + ["Tavily Images"]

        selected = []
        for name in ordered_names:
            for config in self.providers:
                if config.name == name and config.enabled:
                    selected.append(config)
                    break

        return selected

    async def search_all(
        self,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int = 5,
        unbranded_only: bool = False,
        source_filter: Optional[str] = None,
        tavily_budget: Optional[dict] = None,
        deadline: Optional[float] = None,
        collected: Optional[List[Dict[str, Any]]] = None,
        exclude_ddgs: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Quality-first search: run DDGS first. Fallback providers run only when
        DDGS produces zero acceptable images (relevant, valid URL, unique).
        Accepted DDGS images are returned as-is, up to the requested limit;
        other providers never append results just to reach the limit.

        exclude_ddgs skips the DDGS phase entirely. It is used by the service
        rescue path when every acceptable DDGS image fails the display-time
        quality checks, so fallback providers get their chance instead of the
        search returning an empty result.

        deadline is an asyncio loop time. Before a new fallback phase starts the
        manager checks it, so remaining phases are skipped instead of letting an
        outer timeout discard results that are already available.

        collected is an optional caller-owned list. Each completed provider batch
        is appended to it. The caller can keep those results if an outer timeout
        cancels this coroutine. A batch is recorded only after it fully returns,
        so a half-finished provider operation is never used.
        """
        loop = asyncio.get_running_loop()
        if deadline is None:
            deadline = loop.time() + SEARCH_TIMEOUT_SECONDS
        providers = self.get_providers_for_category(query_info, unbranded_only)
        if exclude_ddgs:
            providers = [p for p in providers if p.name != "DDGS Images"]
        # Stop asking more providers only when the requested number of images is met.
        target = max(1, limit)
        logger.info(
            "Provider order for %s: %s",
            query_label(query),
            " -> ".join(c.name for c in providers) or "none",
        )

        # If a specific source is requested, only run that provider.
        if source_filter and source_filter.strip().lower() not in ("", "all"):
            wanted = source_filter.strip().lower()
            selected = [
                c for c in self.providers
                if c.enabled and (wanted in c.name.lower() or c.name.lower() in wanted)
            ]
            if not selected:
                return []
            filtered_results = await self._search_batch(
                configs=selected,
                client=client,
                query=query,
                query_info=query_info,
                limit=limit * 2,
            )
            if collected is not None:
                collected.extend(filtered_results)
            return filtered_results

        if tavily_budget is None:
            tavily_budget = {"remaining": TAVILY_MAX_CALLS_PER_SEARCH, "lock": asyncio.Lock(), "attempted": 0, "completed": 0}

        logger.info(
            "Searching providers for %s (category: %s, unbranded: %s)",
            query_label(query),
            query_info.category,
            unbranded_only,
        )
        log_search_event(
            "search_start",
            query=query,
            language=query_info.detected_language,
            category=query_info.category,
            unbranded_only=unbranded_only,
        )

        def deadline_reached() -> bool:
            return loop.time() >= deadline - 0.5

        # Phase 1: DDGS first. It is free and needs no API key.
        ddgs_configs = [p for p in providers if p.name == "DDGS Images"]
        aggregated: List[Dict[str, Any]] = []
        ddgs_acceptable = 0
        if ddgs_configs:
            ddgs_results = await self._search_batch(
                configs=ddgs_configs,
                client=client,
                query=query,
                query_info=query_info,
                limit=limit * 2,
            )
            self._record_batch(ddgs_results, aggregated, collected)
            ddgs_relevant = self._relevant_count(aggregated, query_info)
            ddgs_acceptable = self._acceptable_count(aggregated, query_info)
            logger.info(
                "DDGS Images first: %d raw image(s), %d relevant (need %d) [%s]",
                len(ddgs_results),
                ddgs_relevant,
                target,
                self._format_source_counts(ddgs_results),
            )
            if ddgs_acceptable > 0:
                logger.info(
                    "DDGS Images produced %d acceptable image(s) for %s. "
                    "Fallback providers are skipped; five is a maximum, not a target.",
                    ddgs_acceptable,
                    query_label(query),
                )
            else:
                logger.info(
                    "DDGS Images produced no acceptable images for %s. "
                    "Moving to fallback providers.",
                    query_label(query),
                )

        if ddgs_acceptable == 0:
            # Phase 2: free providers only if DDGS relevant results are insufficient.
            relevant_count = self._relevant_count(aggregated, query_info)
            if relevant_count < target and deadline_reached():
                log_search_event(
                    "fallback_skipped",
                    query=query,
                    provider_group="facts",
                    reason="deadline",
                    relevant_count=relevant_count,
                )
            elif relevant_count < target:
                fact_configs = [
                    p for p in providers
                    if p.name not in ("DDGS Images", "Tavily Images", "Openverse")
                ]
                if fact_configs:
                    fact_results = await self._search_batch(
                        configs=fact_configs,
                        client=client,
                        query=query,
                        query_info=query_info,
                        limit=limit * 2,
                    )
                    self._record_batch(fact_results, aggregated, collected)
            elif ddgs_configs:
                logger.info(
                    "Facts providers skipped for %s: already %d relevant image(s).",
                    query_label(query),
                    relevant_count,
                )

            # Phase 3: Openverse supplementary only if still insufficient.
            relevant_count = self._relevant_count(aggregated, query_info)
            if relevant_count < target and deadline_reached():
                log_search_event(
                    "fallback_skipped",
                    query=query,
                    provider_group="openverse",
                    reason="deadline",
                    relevant_count=relevant_count,
                )
            elif relevant_count < target:
                openverse_configs = [p for p in providers if p.name == "Openverse"]
                if openverse_configs:
                    ov_results = await self._search_batch(
                        configs=openverse_configs,
                        client=client,
                        query=query,
                        query_info=query_info,
                        limit=limit * 2,
                    )
                    self._record_batch(ov_results, aggregated, collected)
            else:
                logger.info(
                    "Openverse skipped for %s: already %d relevant image(s).",
                    query_label(query),
                    relevant_count,
                )

            # Optional Phase 3b: self-hosted SearXNG / Brand Site supplemental search (only if enabled).
            if brand_site_configured():
                relevant_count = self._relevant_count(aggregated, query_info)
                if relevant_count < target and not deadline_reached():
                    bs_configs = [p for p in self.providers if p.name == "Brand Site" and p.enabled]
                    if bs_configs:
                        bs_results = await self._search_batch(
                            configs=bs_configs, client=client, query=query, query_info=query_info, limit=limit * 2
                        )
                        self._record_batch(bs_results, aggregated, collected)

            if searxng_configured():
                relevant_count = self._relevant_count(aggregated, query_info)
                if relevant_count < target and not deadline_reached():
                    searxng_configs = [
                        p for p in self.providers
                        if p.name == "SearXNG Images" and p.enabled
                    ]
                    if searxng_configs:
                        sx_results = await self._search_batch(
                            configs=searxng_configs,
                            client=client,
                            query=query,
                            query_info=query_info,
                            limit=limit * 2,
                        )
                        self._record_batch(sx_results, aggregated, collected)

            free_count = self._relevant_count(aggregated, query_info)
            logger.info(
                "Free providers done for %s: %d relevant image(s) [%s]",
                query_label(query),
                free_count,
                self._format_source_counts(aggregated),
            )
            log_search_event(
                "free_results",
                query=query,
                language=query_info.detected_language,
                unique_relevant=free_count,
                total_raw=len(aggregated),
                min_free_results=MIN_FREE_RESULTS,
                target_results=target,
            )

            # Phase 4: Tavily only if needed.
            tavily_configs = [p for p in providers if p.name == "Tavily Images"]
            if tavily_configs and TAVILY_ENABLED:
                tavily_provider = tavily_configs[0].provider
                if getattr(tavily_provider, "is_configured", True):
                    if free_count < target and deadline_reached():
                        log_search_event(
                            "tavily_decision",
                            query=query,
                            eligible=False,
                            reason="deadline",
                            free_count=free_count,
                        )
                    elif free_count < target:
                        log_search_event(
                            "tavily_decision",
                            query=query,
                            eligible=True,
                            reason="insufficient_free_results",
                            free_count=free_count,
                        )
                        reserved = False
                        async with tavily_budget["lock"]:
                            if tavily_budget["remaining"] > 0:
                                tavily_budget["remaining"] -= 1
                                tavily_budget["attempted"] += 1
                                reserved = True
                        if reserved:
                            logger.info("Tavily eligible for %s (free=%d)", query_label(query), free_count)
                            tavily_results = await self._search_batch(
                                configs=tavily_configs,
                                client=client,
                                query=query,
                                query_info=query_info,
                                limit=limit * 2,
                            )
                            self._record_batch(tavily_results, aggregated, collected)
                            async with tavily_budget["lock"]:
                                tavily_budget["completed"] += 1
                        else:
                            logger.info("Tavily skipped for %s: budget exhausted", query_label(query))
                    else:
                        logger.info(
                            "Tavily skipped for %s: sufficient free results (%d)",
                            query_label(query),
                            free_count,
                        )
                        log_search_event(
                            "tavily_decision",
                            query=query,
                            eligible=False,
                            reason="sufficient_free_results",
                            free_count=free_count,
                        )
                else:
                    logger.info("Tavily skipped for %s: not configured", query_label(query))
                    log_search_event("tavily_decision", query=query, eligible=False, reason="not_configured")
            else:
                logger.info("Tavily skipped for %s: disabled", query_label(query))
                log_search_event("tavily_decision", query=query, eligible=False, reason="disabled")


        else:
            logger.info(
                "Fallback providers skipped for %s: DDGS Images already produced %d acceptable image(s).",
                query_label(query),
                ddgs_acceptable,
            )
            log_search_event(
                "fallback_skipped",
                query=query,
                provider_group="all",
                reason="ddgs_acceptable",
                ddgs_acceptable=ddgs_acceptable,
            )

        log_search_event(
            "search_complete",
            query=query,
            language=query_info.detected_language,
            raw_candidate_count=len(aggregated),
            accepted_candidate_count=self._relevant_count(aggregated, query_info),
        )
        return aggregated

    @staticmethod
    def _format_source_counts(items: List[Dict[str, Any]]) -> str:
        """Return a readable 'provider=count' list for logs."""
        counts: Dict[str, int] = {}
        for item in items:
            name = (item.get("source") or "unknown").strip() or "unknown"
            counts[name] = counts.get(name, 0) + 1
        if not counts:
            return "no images"
        ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
        return ", ".join(f"{name}={count}" for name, count in ordered)

    @staticmethod
    def _record_batch(
        batch: List[Dict[str, Any]],
        aggregated: List[Dict[str, Any]],
        collected: Optional[List[Dict[str, Any]]],
    ) -> None:
        """Add one fully completed provider batch to the run and the caller list."""
        if not batch:
            return
        aggregated.extend(batch)
        if collected is not None:
            collected.extend(batch)

    def _relevant_count(self, aggregated: List[Dict[str, Any]], query_info: ProcessedQuery) -> int:
        """
        Count normalized unique image URLs that meet the relevance contract.
        Fallback counting must use the same normalization as final deduplication.
        """
        urls = set()
        for item in aggregated:
            raw_url = item.get("image_url")
            if not raw_url:
                continue
            try:
                relevance, _ = calculate_relevance(item, query_info)
            except Exception:
                relevance = 0.0
            if is_relevant_score(relevance):
                urls.add(normalize_image_url(raw_url))
        return len(urls)

    def _acceptable_count(self, items: List[Dict[str, Any]], query_info: ProcessedQuery) -> int:
        """
        Count unique relevant images whose URL is also syntactically valid.
        This is the DDGS acceptance contract: an image only counts when it
        would survive URL validation later in the pipeline, so invalid or
        duplicate-only DDGS output still triggers the fallback providers.
        """
        urls = set()
        for item in items:
            raw_url = item.get("image_url")
            if not raw_url or not is_valid_url_syntax(raw_url):
                continue
            try:
                relevance, _ = calculate_relevance(item, query_info)
            except Exception:
                relevance = 0.0
            if is_relevant_score(relevance):
                urls.add(normalize_image_url(raw_url))
        return len(urls)

    async def _search_batch(
        self,
        configs: List[ProviderConfig],
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int,
    ) -> List[Dict[str, Any]]:
        """Search a batch of providers concurrently and return aggregated results."""
        if not configs:
            return []

        # Skip providers inside a Retry-After cooldown instead of calling a
        # throttled upstream again.
        cooldowns = getattr(self, "_provider_cooldowns", None)
        if cooldowns is None:
            cooldowns = self._provider_cooldowns = {}
        loop = asyncio.get_running_loop()
        now = loop.time()
        active_configs = []
        for config in configs:
            until = cooldowns.get(config.name, 0.0)
            if until > now:
                remaining = round(until - now, 1)
                log_search_event(
                    "provider_skipped",
                    provider=config.name,
                    reason="rate_limit_cooldown",
                    retry_after_seconds=remaining,
                )
                logger.info(
                    "Provider %s skipped: rate-limit cooldown %.0fs remaining",
                    config.name, remaining,
                )
                continue
            active_configs.append(config)

        tasks = []
        for config in active_configs:
            task = self._search_with_timeout(
                config=config,
                client=client,
                query=query,
                query_info=query_info,
                limit=limit,
            )
            tasks.append(task)

        results = await asyncio.gather(*tasks, return_exceptions=True)

        aggregated: List[Dict[str, Any]] = []
        for i, result in enumerate(results):
            provider_name = active_configs[i].name
            if isinstance(result, SearchResult) and result.retry_after > 0:
                # Provider asked us to wait (Retry-After / 429).
                cooldowns[provider_name] = loop.time() + result.retry_after
            if isinstance(result, Exception):
                error_category = type(result).__name__
                logger.warning("Provider %s failed: %s", provider_name, error_category)
                log_search_event(
                    "provider_result",
                    provider=provider_name,
                    success=False,
                    error=error_category,
                    images=0,
                )
                continue
            if isinstance(result, SearchResult):
                log_search_event(
                    "provider_result",
                    provider=provider_name,
                    success=result.success,
                    error=sanitize_query_text(result.error, query),
                    error_kind=result.error_kind or None,
                    http_status=getattr(result, "status_code", None),
                    images=len(result.images or []),
                    latency_ms=round(result.latency_ms, 1),
                )
                if result.success and result.images:
                    logger.info(
                        "%s: %d images (%.0fms) for %s",
                        provider_name,
                        len(result.images),
                        result.latency_ms,
                        query_label(query),
                    )
                    aggregated.extend(result.images)
                elif result.success:
                    logger.info(
                        "%s: 0 images (%.0fms) for %s",
                        provider_name,
                        result.latency_ms,
                        query_label(query),
                    )
                elif not result.success:
                    logger.warning(
                        "%s: %s", provider_name, sanitize_query_text(result.error, query)
                    )

        return aggregated

    async def _search_with_timeout(
        self,
        config: ProviderConfig,
        client: httpx.AsyncClient,
        query: str,
        query_info: ProcessedQuery,
        limit: int,
    ) -> SearchResult:
        """Execute a single provider search with timeout and error isolation."""
        start = time.perf_counter()
        logger.info("Trying provider %s for %s...", config.name, query_label(query))
        try:
            images = await asyncio.wait_for(
                config.provider.search(
                    client=client,
                    query=query,
                    query_info=query_info,
                    limit=limit,
                ),
                timeout=config.timeout,
            )
            latency = (time.perf_counter() - start) * 1000
            return SearchResult(
                images=images,
                provider_name=config.name,
                success=True,
                latency_ms=latency,
            )
        except asyncio.TimeoutError:
            latency = (time.perf_counter() - start) * 1000
            return SearchResult(
                images=[],
                provider_name=config.name,
                success=False,
                error=f"Timeout after {config.timeout}s",
                latency_ms=latency,
                error_kind="timeout",
            )
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            status_code = getattr(e, "status_code", None)
            retry_after = float(getattr(e, "retry_after", 0.0) or 0.0)
            if status_code == 429 or retry_after > 0:
                kind = "rate_limited"
            elif status_code is not None:
                kind = f"http_{status_code}"
            elif isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                kind = "connection"
            elif isinstance(e, httpx.TimeoutException):
                kind = "timeout"
            else:
                kind = type(e).__name__
            return SearchResult(
                images=[],
                provider_name=config.name,
                success=False,
                error=str(e),
                latency_ms=latency,
                retry_after=retry_after,
                error_kind=kind,
                status_code=status_code,
            )

    async def verify_with_ai(
        self,
        images: List[Dict[str, Any]],
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Run AI verification on images to filter/rank by relevance.
        
        Args:
            images: List of image result dicts
            query: Original search query
            category: Product category
            brand: Expected brand (if any)
            
        Returns:
            Images with AI verification results added
        """
        if not self.ai_manager or not self.ai_manager.is_enabled:
            return images

        if not images:
            return images

        logger.info("Running AI verification on %d images for %s", len(images), query_label(query))

        try:
            ai_results = await self.ai_manager.verify_batch(
                images=images,
                query=query,
                category=category,
                brand=brand,
            )

            for img, ai_result in zip(images, ai_results):
                if ai_result:
                    img["ai_verified"] = ai_result.is_relevant
                    img["ai_confidence"] = ai_result.confidence
                    img["ai_product_match"] = ai_result.product_match
                    img["ai_brand_match"] = ai_result.brand_match
                    img["ai_category_match"] = ai_result.category_match
                    img["ai_reasoning"] = ai_result.reasoning
                else:
                    img["ai_verified"] = None
                    img["ai_confidence"] = 0.0

        except Exception as e:
            logger.warning("AI verification failed: %s", sanitize_query_text(e, query))

        return images

    def get_provider_status(self) -> Dict[str, Any]:
        """Get status of all providers for health checks."""
        return {
            config.name: {
                "enabled": config.enabled,
                "configured": getattr(config.provider, "is_configured", True),
                "timeout": config.timeout,
                "priority": config.priority,
            }
            for config in self.providers
        }