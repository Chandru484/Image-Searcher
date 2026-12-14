import os
import base64
import logging
from typing import Optional
import httpx
from app.providers.ai_base import (
    BaseAIVisionProvider,
    AIVerificationResult,
    build_structured_vision_prompt,
    download_image_bytes,
    parse_structured_vision_response,
)
from app.providers.base import retry_after_seconds

logger = logging.getLogger("store_image_finder.providers.gemini")


class GeminiVisionProvider(BaseAIVisionProvider):
    """Google Gemini Vision API provider for image verification."""

    name = "Gemini"
    needs_downloaded_bytes = True

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
    ):
        api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        model = model or os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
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
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> AIVerificationResult:
        """Verify if an image matches the search query using Gemini Vision."""
        if not self.is_available:
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning="Gemini API key not configured",
                infra_error=True,
            )

        if image_bytes is None:
            image_bytes, mime_type, dl_err = await download_image_bytes(image_url)
            if dl_err or not image_bytes:
                return AIVerificationResult(
                    is_relevant=False,
                    confidence=0.0,
                    reasoning=dl_err or "Image fetch failed",
                    infra_error=True,
                )

        mime = mime_type if (mime_type and mime_type.startswith("image/")) else "image/jpeg"
        prompt = self._build_verification_prompt(query, category, brand)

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
                "maxOutputTokens": 350,
                "temperature": 0.1,
            },
        }

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.api_url,
                    json=payload,
                    headers=headers,
                )

                if response.status_code == 429:
                    ra = retry_after_seconds(response, default=60.0)
                    logger.warning("Gemini quota/rate limited (HTTP 429), cooldown %.0fs", ra)
                    return AIVerificationResult(
                        is_relevant=False,
                        confidence=0.0,
                        reasoning="Gemini HTTP 429 rate limited",
                        infra_error=True,
                        retry_after=ra,
                    )

                if response.status_code != 200:
                    logger.warning("Gemini API error: HTTP %s", response.status_code)
                    return AIVerificationResult(
                        is_relevant=False,
                        confidence=0.0,
                        reasoning=f"API error: {response.status_code}",
                        infra_error=True,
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
                reasoning="Request timeout",
                infra_error=True,
            )
        except Exception as e:
            logger.warning("Gemini verification error: %s", type(e).__name__)
            return AIVerificationResult(
                is_relevant=False,
                confidence=0.0,
                reasoning=f"Error: {type(e).__name__}",
                infra_error=True,
            )

    def _build_verification_prompt(
        self,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> str:
        return build_structured_vision_prompt(query, category, brand)

    def _parse_response(
        self,
        content: str,
        query: str,
        category: str,
        brand: Optional[str] = None,
    ) -> AIVerificationResult:
        return parse_structured_vision_response(content)
