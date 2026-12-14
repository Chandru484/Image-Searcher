from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Dict, Any, List
import logging

logger = logging.getLogger("store_image_finder.providers.ai_base")


@dataclass
class AIVerificationResult:
    """Result of AI image verification."""
    is_relevant: bool
    confidence: float
    product_match: Optional[str] = None
    brand_match: Optional[str] = None
    category_match: Optional[str] = None
    reasoning: str = ""
    raw_response: Optional[Dict[str, Any]] = None
    # True when the provider itself failed (HTTP error, timeout, fetch
    # failure, missing key) rather than producing a real assessment.
    # The manager uses this to fall through to the next provider instead
    # of treating an infrastructure failure as a negative verdict.
    infra_error: bool = False


class BaseAIVisionProvider(ABC):
    """Base class for AI vision providers."""

    name: str = "BaseAIVisionProvider"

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
    ) -> AIVerificationResult:
        """
        Verify if an image matches the search query.
        
        Args:
            image_url: URL of the image to verify
            query: Original search query
            category: Product category
            brand: Expected brand (if any)
            
        Returns:
            AIVerificationResult with relevance assessment
        """
        pass

    async def verify_batch(
        self,
        images: List[Dict[str, Any]],
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> List[AIVerificationResult]:
        """Verify multiple images. Default implementation runs sequentially."""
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
    Manages multiple AI vision providers with free-first policy.
    
    Priority order (free-first):
    1. Groq (free tier)
    2. Google Gemini (free tier)
    3. OpenAI (paid, disabled by default)
    4. Local CLIP (optional, CPU)
    """

    def __init__(self):
        self.providers: List[BaseAIVisionProvider] = []
        self._enabled = False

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

    async def verify_image(
        self,
        image_url: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> Optional[AIVerificationResult]:
        """
        Verify image using first available provider.
        
        Returns result from first successful provider, or None if all fail.
        """
        if not self.is_enabled:
            return None

        for provider in self.providers:
            try:
                logger.debug(f"Verifying image with {provider.name}")
                result = await provider.verify_image(image_url, query, category, brand)
                if result is not None and not getattr(result, "infra_error", False):
                    logger.debug(f"{provider.name} verification: relevant={result.is_relevant}, confidence={result.confidence:.2f}")
                    return result
                if result is not None:
                    logger.debug(f"{provider.name} infra failure, trying next provider")
            except Exception as e:
                logger.warning(f"{provider.name} verification failed: {e}")
                continue

        return None

    async def verify_batch(
        self,
        images: List[Dict[str, Any]],
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> List[Optional[AIVerificationResult]]:
        """Verify multiple images using available providers."""
        if not self.is_enabled:
            return [None] * len(images)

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