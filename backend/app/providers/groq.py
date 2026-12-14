import os
import json
import logging
from typing import Optional, Dict, Any
import httpx
from app.providers.ai_base import BaseAIVisionProvider, AIVerificationResult

logger = logging.getLogger("store_image_finder.providers.groq")


class GroqVisionProvider(BaseAIVisionProvider):
    """Groq Vision API provider for image verification."""

    name = "Groq"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
    ):
        api_key = api_key or os.getenv("GROQ_API_KEY", "").strip()
        model = model or os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
        super().__init__(api_key=api_key, model=model, timeout=timeout)
        self.api_url = "https://api.groq.com/openai/v1/chat/completions"

    def _check_availability(self):
        """Check if Groq is available."""
        self._available = bool(self.api_key)

    async def verify_image(
        self,
        image_url: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> AIVerificationResult:
        """
        Verify if an image matches the search query using Groq Vision.
        """
        if not self.is_available:
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning="Groq API key not configured", infra_error=True,
            )

        prompt = self._build_verification_prompt(query, category, brand)

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }
            ],
            "max_tokens": 300,
            "temperature": 0.1,
        }

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.api_url,
                    json=payload,
                    headers=headers,
                )

                if response.status_code != 200:
                    logger.warning(f"Groq API error: {response.status_code} - {response.text}")
                    return AIVerificationResult(
                        is_relevant=False,
                        confidence=0.0,
                        reasoning=f"API error: {response.status_code}", infra_error=True,
                    )

                data = response.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")

                return self._parse_response(content, query, category, brand)

        except httpx.TimeoutException:
            logger.warning("Groq request timed out")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning="Request timeout", infra_error=True,
            )
        except Exception as e:
            logger.warning(f"Groq verification error: {e}")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning=f"Error: {str(e)}", infra_error=True,
            )

    def _build_verification_prompt(
        self,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> str:
        """Build the verification prompt for the vision model."""
        brand_text = f" (brand: {brand})" if brand else ""
        return f"""Analyze this image and determine if it shows a product matching: "{query}"{brand_text}
Category: {category}

Respond ONLY with a JSON object:
{{
    "is_relevant": true/false,
    "confidence": 0.0-1.0,
    "product_match": "product name if identified",
    "brand_match": "brand name if identified", 
    "category_match": "category if identified",
    "reasoning": "brief explanation"
}}"""

    def _parse_response(
        self,
        content: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> AIVerificationResult:
        """Parse the model response into a verification result."""
        try:
            # Try to extract JSON from response
            content = content.strip()
            if content.startswith("```json"):
                content = content[7:]
            if content.endswith("```"):
                content = content[:-3]
            content = content.strip()

            data = json.loads(content)

            return AIVerificationResult(
                is_relevant=data.get("is_relevant", False),
                confidence=float(data.get("confidence", 0.0)),
                product_match=data.get("product_match"),
                brand_match=data.get("brand_match"),
                category_match=data.get("category_match"),
                reasoning=data.get("reasoning", ""),
                raw_response={"content": content},
            )
        except json.JSONDecodeError:
            logger.warning(f"Failed to parse Groq response as JSON: {content[:200]}")
            # Fallback: check for keywords
            content_lower = content.lower()
            is_relevant = any(kw in content_lower for kw in ["yes", "true", "match", "relevant"])
            return AIVerificationResult(
                is_relevant=is_relevant,
                confidence=0.5 if is_relevant else 0.0,
                reasoning="Parsed from unstructured response",
                raw_response={"content": content},
            )
        except Exception as e:
            logger.warning(f"Error parsing Groq response: {e}")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning=f"Parse error: {e}",
            )