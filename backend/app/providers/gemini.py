import os
import json
import base64
import logging
from typing import Optional, Dict, Any
import httpx
from app.providers.ai_base import BaseAIVisionProvider, AIVerificationResult

logger = logging.getLogger("store_image_finder.providers.gemini")


class GeminiVisionProvider(BaseAIVisionProvider):
    """Google Gemini Vision API provider for image verification."""

    name = "Gemini"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
    ):
        api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        model = model or os.getenv("GEMINI_VISION_MODEL", "gemini-1.5-flash")
        super().__init__(api_key=api_key, model=model, timeout=timeout)
        self.api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"

    def _check_availability(self):
        """Check if Gemini is available."""
        self._available = bool(self.api_key)

    async def verify_image(
        self,
        image_url: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> AIVerificationResult:
        """
        Verify if an image matches the search query using Gemini Vision.
        """
        if not self.is_available:
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning="Gemini API key not configured", infra_error=True,
            )

        prompt = self._build_verification_prompt(query, category, brand)

        # Gemini's file_data.file_uri only accepts Files-API uploads, not
        # arbitrary image URLs. Download the image (bounded) and send it as
        # inline base64 data instead.
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout, 15.0)) as dl:
                img_resp = await dl.get(image_url)
                img_resp.raise_for_status()
            image_bytes = img_resp.content
            if len(image_bytes) > 6 * 1024 * 1024:
                return AIVerificationResult(
                    is_relevant=False,
                    confidence=0.0,
                    reasoning="Image too large for inline verification", infra_error=True,
                )
            mime = img_resp.headers.get("content-type", "image/jpeg").split(";")[0]
            if not mime.startswith("image/"):
                mime = "image/jpeg"
        except Exception as e:
            logger.warning(f"Gemini image fetch failed for {image_url}: {e}")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning=f"Image fetch failed: {str(e)[:80]}", infra_error=True,
            )

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": mime,
                                "data": base64.b64encode(image_bytes).decode("ascii"),
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "maxOutputTokens": 300,
                "temperature": 0.1,
            },
        }

        headers = {
            "Content-Type": "application/json",
        }

        params = {"key": self.api_key}

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.api_url,
                    json=payload,
                    headers=headers,
                    params=params,
                )

                if response.status_code != 200:
                    logger.warning(f"Gemini API error: {response.status_code} - {response.text}")
                    return AIVerificationResult(
                        is_relevant=False,
                        confidence=0.0,
                        reasoning=f"API error: {response.status_code}", infra_error=True,
                    )

                data = response.json()
                content = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )

                return self._parse_response(content, query, category, brand)

        except httpx.TimeoutException:
            logger.warning("Gemini request timed out")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning="Request timeout", infra_error=True,
            )
        except Exception as e:
            logger.warning(f"Gemini verification error: {e}")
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
            logger.warning(f"Failed to parse Gemini response as JSON: {content[:200]}")
            content_lower = content.lower()
            is_relevant = any(kw in content_lower for kw in ["yes", "true", "match", "relevant"])
            return AIVerificationResult(
                is_relevant=is_relevant,
                confidence=0.5 if is_relevant else 0.0,
                reasoning="Parsed from unstructured response",
                raw_response={"content": content},
            )
        except Exception as e:
            logger.warning(f"Error parsing Gemini response: {e}")
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning=f"Parse error: {e}",
            )