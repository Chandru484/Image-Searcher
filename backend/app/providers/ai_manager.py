import os
import logging
from typing import Optional, List
from app.providers.ai_base import AIProviderManager as BaseAIProviderManager
from app.providers.groq import GroqVisionProvider
from app.providers.gemini import GeminiVisionProvider
from app.providers.openai_vision import OpenAIVisionProvider

logger = logging.getLogger("store_image_finder.providers.ai_manager")


class AIProviderManager(BaseAIProviderManager):
    """
    AI Provider Manager with free-first policy.
    
    Initializes providers in priority order:
    1. Groq (free tier - 30 RPM, 6000 TPM)
    2. Google Gemini (free tier - 15 RPM, 1M TPM)
    3. OpenAI (paid, disabled by default)
    4. Local CLIP (optional, CPU)
    """

    def __init__(self):
        super().__init__()
        self._initialize_providers()

    def _initialize_providers(self):
        """Initialize all available providers in priority order."""
        
        # 1. Groq - Free tier, fast, good vision model
        # Verified working on this account's free tier (qwen vision model).
        groq_provider = GroqVisionProvider(
            api_key=os.getenv("GROQ_API_KEY", "").strip() or None,
            model=os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b"),
            timeout=float(os.getenv("AI_PROVIDER_TIMEOUT", "30")),
        )
        self.add_provider(groq_provider)

        # 2. Google Gemini - Free tier, generous limits
        gemini_provider = GeminiVisionProvider(
            api_key=os.getenv("GEMINI_API_KEY", "").strip() or None,
            # gemini-2.5-flash is retired for new users; 3.5-flash-lite verified.
            model=os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite"),
            timeout=float(os.getenv("AI_PROVIDER_TIMEOUT", "30")),
        )
        self.add_provider(gemini_provider)

        # 3. OpenAI - Paid, disabled by default
        openai_enabled = os.getenv("OPENAI_ENABLED", "false").lower() == "true"
        if openai_enabled:
            openai_provider = OpenAIVisionProvider(
                api_key=os.getenv("OPENAI_API_KEY", "").strip() or None,
                model=os.getenv("OPENAI_VISION_MODEL", "gpt-4o-mini"),
                timeout=float(os.getenv("AI_PROVIDER_TIMEOUT", "30")),
            )
            self.add_provider(openai_provider)
        else:
            logger.debug("OpenAI provider disabled (set OPENAI_ENABLED=true to enable)")

        # 4. Local CLIP - Optional, runs on CPU (future implementation)
        clip_enabled = os.getenv("CLIP_ENABLED", "false").lower() == "true"
        if clip_enabled:
            logger.info("Local CLIP provider enabled (not yet implemented)")
            # TODO: Add CLIP provider when needed

        if not self.is_enabled:
            logger.info("No AI providers configured. AI verification disabled.")
            logger.info("Set GROQ_API_KEY or GEMINI_API_KEY to enable free AI verification")