from app.providers.base import BaseImageProvider
from app.providers.openfoodfacts import OpenFoodFactsProvider
from app.providers.openbeautyfacts import OpenBeautyFactsProvider
from app.providers.openproductsfacts import OpenProductsFactsProvider
from app.providers.wikimedia import WikimediaCommonsProvider
from app.providers.openverse import OpenverseProvider
from app.providers.ddgs import DDGSImageProvider
from app.providers.tavily import TavilyImageProvider
from app.providers.ai_base import BaseAIVisionProvider, AIVerificationResult, AIProviderManager
from app.providers.groq import GroqVisionProvider
from app.providers.gemini import GeminiVisionProvider
from app.providers.openai_vision import OpenAIVisionProvider
from app.providers.ai_manager import AIProviderManager as AIManager

__all__ = [
    "BaseImageProvider",
    "OpenFoodFactsProvider",
    "OpenBeautyFactsProvider",
    "OpenProductsFactsProvider",
    "WikimediaCommonsProvider",
    "OpenverseProvider",
    "DDGSImageProvider",
    "TavilyImageProvider",
    "BaseAIVisionProvider",
    "AIVerificationResult",
    "AIProviderManager",
    "GroqVisionProvider",
    "GeminiVisionProvider",
    "OpenAIVisionProvider",
    "AIManager",
]
