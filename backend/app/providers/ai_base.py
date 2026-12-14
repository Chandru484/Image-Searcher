from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional, Dict, Any, List, Tuple
import asyncio
import logging
import os
import re
import time

import httpx

from app.services.image_validator import is_valid_url_syntax
from app.services.query_processor import normalize_text

logger = logging.getLogger("store_image_finder.providers.ai_base")

DEFAULT_AI_MAX_IMAGE_BYTES = int(os.getenv("AI_VERIFY_MAX_IMAGE_BYTES", str(4 * 1024 * 1024)))
DEFAULT_AI_DOWNLOAD_TIMEOUT = float(os.getenv("AI_IMAGE_DOWNLOAD_TIMEOUT", "8.0"))
DEFAULT_AI_CONCURRENCY = max(1, int(os.getenv("AI_VERIFY_CONCURRENCY", "2")))
DEFAULT_AI_CACHE_TTL = float(os.getenv("AI_VERIFY_CACHE_TTL", "3600"))
DEFAULT_AI_CACHE_MAX = max(16, int(os.getenv("AI_VERIFY_CACHE_MAX", "512")))
DEFAULT_AI_USER_AGENT = "StoreImageFinder/1.0 (visual-verification)"


@dataclass
class AIVerificationResult:
    """Structured result of AI image verification."""
    is_relevant: bool
    confidence: float
    product_match: Optional[str] = None
    brand_match: Optional[str] = None
    category_match: Optional[str] = None
    reasoning: str = ""
    raw_response: Optional[Dict[str, Any]] = None
    # True when the provider itself failed (HTTP error, timeout, fetch
    # failure, missing key) rather than producing a real assessment.
    infra_error: bool = False
    # Stage 3.70 structured visual-inspection fields
    detected_brand: Optional[str] = None
    detected_product: Optional[str] = None
    detected_variant: Optional[str] = None
    detected_size: Optional[str] = None
    packaging_visible: Optional[bool] = None
    catalogue_quality: Optional[str] = None
    rejection_reason: Optional[str] = None
    retry_after: float = 0.0

    def __post_init__(self):
        if self.detected_brand is None and self.brand_match:
            self.detected_brand = self.brand_match
        elif self.brand_match is None and self.detected_brand:
            self.brand_match = self.detected_brand

        if self.detected_product is None and self.product_match:
            self.detected_product = self.product_match
        elif self.product_match is None and self.detected_product:
            self.product_match = self.detected_product

    @property
    def relevant(self) -> bool:
        return bool(self.is_relevant)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "relevant": bool(self.is_relevant),
            "detected_brand": self.detected_brand,
            "detected_product": self.detected_product,
            "detected_variant": self.detected_variant,
            "detected_size": self.detected_size,
            "packaging_visible": self.packaging_visible,
            "catalogue_quality": self.catalogue_quality,
            "confidence": round(float(self.confidence), 3),
            "rejection_reason": self.rejection_reason,
        }


def build_structured_vision_prompt(
    query: str,
    category: str,
    brand: Optional[str] = None,
) -> str:
    """Shared prompt for Gemini Vision and Groq Vision."""
    brand_text = f" (expected brand: {brand})" if brand else ""
    return f"""Inspect this image for an Indian e-commerce grocery/supermarket catalogue.
Target query: "{query}"{brand_text}
Expected category: {category or "General"}

Evaluate carefully:
1. Exact product and brand identity visible on the product/packaging.
2. Product variant (flavour, type, form) and package size/weight if visible.
3. Whether genuine physical product packaging (or genuine fresh produce if unbranded) is visible.
4. Background & catalogue suitability (clean/white background vs cluttered photo).
5. Reject if the image is clipart, a standalone logo, a stock illustration, a collage/banner, or an unrelated product/wrong brand/wrong size.

Respond ONLY with valid JSON:
{{
  "relevant": true/false,
  "detected_brand": "brand name or null",
  "detected_product": "product name or null",
  "detected_variant": "variant or null",
  "detected_size": "package size e.g. 100g or null",
  "packaging_visible": true/false,
  "catalogue_quality": "clean_packshot" | "acceptable" | "poor" | "non_product",
  "confidence": 0.0-1.0,
  "rejection_reason": "clipart" | "logo" | "stock_image" | "collage" | "unrelated_product" | "brand_mismatch" | "size_mismatch" | "poor_quality" | null,
  "category_match": "category or null",
  "reasoning": "concise 1-sentence reason"
}}"""


def parse_structured_vision_response(content: str) -> AIVerificationResult:
    """Parse vision JSON output into AIVerificationResult."""
    text = (content or "").strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # Handle models that include leading/trailing prose around a JSON object
    if text and not text.startswith("{"):
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            text = match.group(0)

    try:
        data = json_loads_safe(text)
        if not isinstance(data, dict):
            raise ValueError("JSON root is not an object")

        raw_rel = data.get("relevant")
        if raw_rel is None:
            raw_rel = data.get("is_relevant", False)
        is_rel = bool(raw_rel)

        try:
            conf = max(0.0, min(1.0, float(data.get("confidence", 0.0) or 0.0)))
        except (TypeError, ValueError):
            conf = 0.0

        det_brand = _clean_opt_str(data.get("detected_brand") or data.get("brand_match"))
        det_prod = _clean_opt_str(data.get("detected_product") or data.get("product_match"))
        det_var = _clean_opt_str(data.get("detected_variant"))
        det_size = _clean_opt_str(data.get("detected_size"))
        cat_match = _clean_opt_str(data.get("category_match"))
        cat_qual = _clean_opt_str(data.get("catalogue_quality"))
        rej_reason = _clean_opt_str(data.get("rejection_reason"))
        if rej_reason and rej_reason.lower() in ("none", "null", "n/a"):
            rej_reason = None

        pkg_vis = data.get("packaging_visible")
        if pkg_vis is not None:
            pkg_vis = bool(pkg_vis)

        if rej_reason in ("clipart", "logo", "stock_image", "collage", "unrelated_product", "brand_mismatch", "size_mismatch"):
            is_rel = False

        return AIVerificationResult(
            is_relevant=is_rel,
            confidence=conf,
            product_match=det_prod,
            brand_match=det_brand,
            category_match=cat_match,
            reasoning=_clean_opt_str(data.get("reasoning")) or "",
            detected_brand=det_brand,
            detected_product=det_prod,
            detected_variant=det_var,
            detected_size=det_size,
            packaging_visible=pkg_vis,
            catalogue_quality=cat_qual,
            rejection_reason=rej_reason,
            raw_response={"parsed": True},
        )
    except Exception:
        logger.warning("Failed to parse vision response as JSON (len=%d)", len(text))
        return AIVerificationResult(
            is_relevant=False,
            confidence=0.0,
            reasoning="Invalid JSON from vision model",
            infra_error=True,
        )


def _clean_opt_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "null", "unknown"):
        return None
    return s


def json_loads_safe(text: str) -> Any:
    import json
    return json.loads(text)


async def download_image_bytes(
    image_url: str,
    max_bytes: int = DEFAULT_AI_MAX_IMAGE_BYTES,
    timeout: float = DEFAULT_AI_DOWNLOAD_TIMEOUT,
) -> Tuple[Optional[bytes], Optional[str], Optional[str]]:
    """Securely download image bytes with URL validation, timeout, and size cap.

    Returns (bytes, mime_type, error_reason).
    """
    if not is_valid_url_syntax(image_url):
        return None, None, "invalid_image_url"

    from urllib.parse import urlparse
    import ipaddress
    host = (urlparse(image_url).hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain"):
        return None, None, "invalid_image_url"
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            return None, None, "invalid_image_url"
    except ValueError:
        pass

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": DEFAULT_AI_USER_AGENT},
        ) as client:
            async with client.stream("GET", image_url) as resp:
                if resp.status_code != 200:
                    return None, None, f"http_{resp.status_code}"
                ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                if ctype and not ctype.startswith("image/"):
                    return None, None, f"non_image_content_type:{ctype}"
                content_len = resp.headers.get("content-length")
                if content_len:
                    try:
                        if int(content_len) > max_bytes:
                            return None, None, "image_too_large"
                    except ValueError:
                        pass

                chunks: List[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        return None, None, "image_too_large"
                    chunks.append(chunk)

                data = b"".join(chunks)
                if not data:
                    return None, None, "empty_image"
                mime = ctype if ctype.startswith("image/") else "image/jpeg"
                return data, mime, None
    except httpx.TimeoutException:
        return None, None, "image_download_timeout"
    except Exception as e:
        return None, None, f"image_download_error:{type(e).__name__}"


class BaseAIVisionProvider(ABC):
    """Base class for AI vision providers."""

    name: str = "BaseAIVisionProvider"
    needs_downloaded_bytes: bool = False

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
    ):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._available = False
        self._check_availability()

    def _check_availability(self):
        """Check if provider is available (has API key and dependencies)."""
        self._available = bool(self.api_key)

    @property
    def is_available(self) -> bool:
        return self._available

    @abstractmethod
    async def verify_image(
        self,
        image_url: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> AIVerificationResult:
        """Verify if an image matches the search query."""
        pass

    async def verify_batch(
        self,
        images: List[Dict[str, Any]],
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> List[AIVerificationResult]:
        """Verify multiple images sequentially."""
        results = []
        for img in images:
            result = await self.verify_image(
                img.get("image_url", ""),
                query,
                category,
                brand,
            )
            results.append(result)
        return results


class AIProviderManager:
    """
    Manages multiple AI vision providers with free-first policy,
    in-memory result caching, concurrency limits, and quota cooldowns.

    Priority order (free-first):
    1. Groq (free tier)
    2. Google Gemini (free tier)
    3. OpenAI (paid, disabled by default)
    4. Local CLIP (optional, CPU)
    """

    def __init__(self):
        self.providers: List[BaseAIVisionProvider] = []
        self._enabled = False
        self._cache: OrderedDict[Tuple[str, str, str, str], Tuple[float, AIVerificationResult]] = OrderedDict()
        self._cooldowns: Dict[str, float] = {}
        self._concurrency = DEFAULT_AI_CONCURRENCY

    def add_provider(self, provider: BaseAIVisionProvider):
        """Add a provider to the manager."""
        if provider.is_available:
            self.providers.append(provider)
            self._enabled = True
            logger.info(f"AI Provider registered: {provider.name} ({provider.model})")
        else:
            logger.debug(f"AI Provider not available: {provider.name} (no API key)")

    def get_available_providers(self) -> List[BaseAIVisionProvider]:
        """Get list of available providers in priority order."""
        return self.providers

    @property
    def is_enabled(self) -> bool:
        return self._enabled and len(self.providers) > 0

    def _cache_key(
        self, image_url: str, query: str, category: str, brand: Optional[str]
    ) -> Tuple[str, str, str, str]:
        return (
            (image_url or "").strip(),
            normalize_text(query),
            normalize_text(category or ""),
            normalize_text(brand or ""),
        )

    def _get_cached(self, key: Tuple[str, str, str, str]) -> Optional[AIVerificationResult]:
        entry = self._cache.get(key)
        if not entry:
            return None
        ts, res = entry
        if time.time() - ts > DEFAULT_AI_CACHE_TTL:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return res

    def _set_cached(self, key: Tuple[str, str, str, str], res: AIVerificationResult) -> None:
        if res.infra_error:
            return
        self._cache[key] = (time.time(), res)
        self._cache.move_to_end(key)
        while len(self._cache) > DEFAULT_AI_CACHE_MAX:
            self._cache.popitem(last=False)

    async def verify_image(
        self,
        image_url: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> Optional[AIVerificationResult]:
        """Verify one image using cache + bounded download + free-first fallback."""
        if not self.is_enabled:
            return None

        key = self._cache_key(image_url, query, category, brand)
        cached = self._get_cached(key)
        if cached is not None:
            return cached

        img_bytes: Optional[bytes] = None
        mime_type: Optional[str] = None
        if any(getattr(p, "needs_downloaded_bytes", False) for p in self.providers):
            img_bytes, mime_type, dl_err = await download_image_bytes(image_url)
            if dl_err or not img_bytes:
                logger.debug("AI verification image download skipped (%s)", dl_err)
                return AIVerificationResult(
                    is_relevant=False,
                    confidence=0.0,
                    reasoning=dl_err or "image_download_failed",
                    infra_error=True,
                )

        now = time.time()
        for provider in self.providers:
            until = self._cooldowns.get(provider.name, 0.0)
            if until > now:
                logger.debug("%s in quota cooldown (%.0fs left)", provider.name, until - now)
                continue
            try:
                if getattr(provider, "needs_downloaded_bytes", False):
                    result = await provider.verify_image(
                        image_url,
                        query,
                        category,
                        brand,
                        image_bytes=img_bytes,
                        mime_type=mime_type,
                    )
                else:
                    result = await provider.verify_image(
                        image_url,
                        query,
                        category,
                        brand,
                    )
                if result is not None and not getattr(result, "infra_error", False):
                    self._set_cached(key, result)
                    return result
                if result is not None and getattr(result, "retry_after", 0.0) > 0:
                    self._cooldowns[provider.name] = time.time() + float(result.retry_after)
            except Exception as e:
                logger.warning("%s verification failed: %s", provider.name, type(e).__name__)
                continue

        return None

    async def verify_batch(
        self,
        images: List[Dict[str, Any]],
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> List[Optional[AIVerificationResult]]:
        """Verify multiple images with bounded concurrency and caching."""
        if not self.is_enabled:
            return []

        sem = asyncio.Semaphore(self._concurrency)

        async def _verify_one(img: Dict[str, Any]) -> Optional[AIVerificationResult]:
            async with sem:
                return await self.verify_image(
                    img.get("image_url", ""),
                    query,
                    category,
                    brand,
                )

        return list(await asyncio.gather(*[_verify_one(img) for img in images]))
