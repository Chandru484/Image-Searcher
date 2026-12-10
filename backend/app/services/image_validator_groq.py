import os
import logging
import json
from typing import Optional
from dataclasses import dataclass

import httpx

logger = logging.getLogger("store_image_finder.groq_validator")


@dataclass
class ValidationResult:
    is_valid: bool
    confidence: float
    reason: str


class GroqImageValidator:
    """Validates product images using Groq's qwen vision model."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "qwen/qwen3.8-27b",
        timeout: float = 10.0,
        confidence_threshold: float = 0.7,
    ):
        self.api_key = api_key or os.getenv("GROQ_API_KEY", "").strip()
        self.model = model
        self.timeout = timeout
        self.confidence_threshold = confidence_threshold

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _build_prompt(self, product_name: str) -> str:
        return f"""Analyze this image and determine if it shows a real product photo of: "{product_name}"

Return ONLY a JSON object with this exact structure:
{{
    "is_valid": true/false,
    "confidence": 0.0-1.0,
    "reason": "brief explanation"
}}

REJECT (is_valid: false) if the image shows:
- Logos, banners, or promotional graphics
- Placeholder/stock images (gray boxes, text-only)
- Unrelated products or categories
- Low quality, blurry, or heavily watermarked images
- Marketing collateral, advertisements, or UI screenshots

ACCEPT (is_valid: true) only if the image shows:
- A clear product photo of the requested item
- Product packaging that matches the product name
- Real photographs of the actual product"""

    async def validate(self, product_name: str, image_url: str) -> ValidationResult:
        """Validate a single image URL against the product name."""
        if not self.is_configured:
            logger.debug("GROQ_API_KEY not configured, skipping validation")
            return ValidationResult(
                is_valid=True,
                confidence=1.0,
                reason="Validation disabled (no API key)"
            )

        # Use httpx directly to disable retries on 429
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": self._build_prompt(product_name)},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": 150,
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    json=payload,
                    headers=headers,
                )

            if response.status_code == 429:
                logger.warning(f"Groq rate limited (429) for {image_url}, allowing as fallback")
                return ValidationResult(
                    is_valid=True,
                    confidence=0.5,
                    reason="Rate limited, allowed as fallback"
                )

            if response.status_code != 200:
                logger.warning(f"Groq API error {response.status_code}: {response.text[:200]}")
                return ValidationResult(
                    is_valid=True,
                    confidence=0.5,
                    reason=f"API error {response.status_code}, allowed as fallback"
                )

            data = response.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
            result_data = json.loads(content)

            is_valid = bool(result_data.get("is_valid", False))
            confidence = float(result_data.get("confidence", 0.0))
            reason = str(result_data.get("reason", ""))

            return ValidationResult(
                is_valid=is_valid,
                confidence=confidence,
                reason=reason,
            )

        except httpx.TimeoutException:
            logger.warning(f"Groq validation timeout for {image_url}")
            return ValidationResult(
                is_valid=True,
                confidence=0.5,
                reason="Timeout, allowed as fallback"
            )
        except Exception as e:
            logger.warning(f"Groq validation error for {image_url}: {e}")
            return ValidationResult(
                is_valid=True,
                confidence=0.5,
                reason=f"Validation error, allowed as fallback: {str(e)[:100]}"
            )


async def validate_product_image(product_name: str, image_url: str) -> ValidationResult:
    """Convenience function to validate a single product image."""
    validator = GroqImageValidator()
    return await validator.validate(product_name, image_url)


async def validate_and_select_best(
    product_name: str,
    candidate_urls: list[str],
    confidence_threshold: float = 0.7,
) -> Optional[str]:
    """
    Validate candidate URLs and return the first valid one meeting the threshold.
    Returns None if no valid images found.
    If Groq is not configured, returns the first URL (no validation).
    """
    validator = GroqImageValidator(confidence_threshold=confidence_threshold)

    # If validation is disabled (no API key), return first URL without validation
    if not validator.is_configured:
        logger.debug("Groq validation disabled, returning first candidate")
        return candidate_urls[0] if candidate_urls else None

    for url in candidate_urls:
        result = await validator.validate(product_name, url)
        logger.info(f"Validation: {url} -> valid={result.is_valid}, confidence={result.confidence:.2f}, reason={result.reason}")

        if result.is_valid and result.confidence >= confidence_threshold:
            logger.info(f"Selected valid image: {url}")
            return url

    logger.warning(f"No valid images found for {product_name} among {len(candidate_urls)} candidates")
    return None