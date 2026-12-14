"""Stage 3.70 — AI visual relevance verification, recovery, safety, and caching tests."""
import os
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.providers import ai_base
from app.providers.ai_base import (
    AIProviderManager,
    AIVerificationResult,
    BaseAIVisionProvider,
    download_image_bytes,
    parse_structured_vision_response,
)
from app.providers.gemini import GeminiVisionProvider
from app.providers.groq import GroqVisionProvider
from app.services.image_ranker import (
    MIN_RELEVANCE_THRESHOLD,
    ai_verdict_contradicts_query,
    is_recoverable_title_gap,
)
from app.services.image_search import ImageSearchService
from app.services.query_processor import process_query


class StubVisionProvider(BaseAIVisionProvider):
    name = "StubVision"

    def __init__(self, verdict: AIVerificationResult, model="stub-1"):
        super().__init__(api_key="stub-key", model=model, timeout=5.0)
        self.verdict = verdict
        self.calls = 0

    async def verify_image(self, image_url, query, category, brand=None, image_bytes=None, mime_type=None):
        self.calls += 1
        return self.verdict


def test_parse_structured_vision_response_fields_and_clipart_rejection():
    raw = """```json
    {
      "relevant": true,
      "detected_brand": "3 Roses",
      "detected_product": "Dust Tea",
      "detected_variant": "Natural Care",
      "detected_size": "100g",
      "packaging_visible": true,
      "catalogue_quality": "clean_packshot",
      "confidence": 0.94,
      "rejection_reason": null,
      "category_match": "Beverages and Snacks",
      "reasoning": "Genuine 3 Roses 100g pack on white background."
    }
    ```"""
    res = parse_structured_vision_response(raw)
    d = res.to_dict()
    assert d["relevant"] is True
    assert d["detected_brand"] == "3 Roses"
    assert d["detected_product"] == "Dust Tea"
    assert d["detected_variant"] == "Natural Care"
    assert d["detected_size"] == "100g"
    assert d["packaging_visible"] is True
    assert d["catalogue_quality"] == "clean_packshot"
    assert d["confidence"] == 0.94
    assert d["rejection_reason"] is None

    # Rejection reason overrides even if model emitted relevant=true
    clip_raw = '{"relevant": true, "rejection_reason": "clipart", "confidence": 0.9}'
    clip_res = parse_structured_vision_response(clip_raw)
    assert clip_res.is_relevant is False
    assert clip_res.rejection_reason == "clipart"


@pytest.mark.asyncio
async def test_download_image_bytes_enforces_size_and_content_type(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/big.jpg":
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"x" * 2048)
        if request.url.path == "/html":
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>nope</html>")
        return httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG\r\n\x1a\n" + b"0" * 50)

    orig_client = ai_base.httpx.AsyncClient
    monkeypatch.setattr(
        ai_base.httpx,
        "AsyncClient",
        lambda **kw: orig_client(transport=httpx.MockTransport(handler), **kw),
    )

    data, mime, err = await download_image_bytes("https://img.example.com/ok.png", max_bytes=1024)
    assert err is None and mime == "image/png" and len(data) > 0

    data2, _, err2 = await download_image_bytes("https://img.example.com/big.jpg", max_bytes=512)
    assert data2 is None and err2 == "image_too_large"

    data3, _, err3 = await download_image_bytes("https://img.example.com/html", max_bytes=1024)
    assert data3 is None and err3.startswith("non_image_content_type")

    data4, _, err4 = await download_image_bytes("http://127.0.0.1/secret.jpg")
    assert data4 is None and err4 == "invalid_image_url"


@pytest.mark.asyncio
async def test_ai_manager_cache_and_quota_cooldown_fallback(monkeypatch):
    monkeypatch.setattr(
        ai_base,
        "download_image_bytes",
        AsyncMock(return_value=(b"fakebytes", "image/jpeg", None)),
    )
    mgr = AIProviderManager()
    p_groq = StubVisionProvider(
        AIVerificationResult(is_relevant=False, confidence=0.0, infra_error=True, retry_after=60.0),
        model="qwen-stub",
    )
    p_groq.name = "Groq"
    p_gemini = StubVisionProvider(
        AIVerificationResult(
            is_relevant=True,
            confidence=0.95,
            detected_brand="3 Roses",
            detected_product="Tea",
            detected_size="100g",
            packaging_visible=True,
            catalogue_quality="clean_packshot",
        ),
        model="gemini-stub",
    )
    p_gemini.name = "Gemini"
    mgr.add_provider(p_groq)
    mgr.add_provider(p_gemini)

    r1 = await mgr.verify_image("https://img.example.com/a.jpg", "3 roses 100g", "Beverages and Snacks", "3 Roses")
    assert r1 is not None and r1.is_relevant is True
    assert p_groq.calls == 1 and p_gemini.calls == 1

    # Second call for same URL+query hits cache -> zero provider calls
    r2 = await mgr.verify_image("https://img.example.com/a.jpg", "3 roses 100g", "Beverages and Snacks", "3 Roses")
    assert r2 is not None and r2.confidence == 0.95
    assert p_groq.calls == 1 and p_gemini.calls == 1

    # New URL while Groq is in cooldown skips Groq completely
    r3 = await mgr.verify_image("https://img.example.com/b.jpg", "3 roses 100g", "Beverages and Snacks", "3 Roses")
    assert r3 is not None and r3.is_relevant is True
    assert p_groq.calls == 1 and p_gemini.calls == 2


def test_contradictory_evidence_never_recoverable():
    qi = process_query("3 roses 100g")
    # Missing title evidence, no contradiction -> recoverable
    assert is_recoverable_title_gap({"product_name": "Natural Care Tea Pack", "image_url": "https://a.com/1.jpg"}, qi) is True
    # Competing brand -> NOT recoverable
    assert is_recoverable_title_gap({"product_name": "Red Label Tea 100g", "image_url": "https://a.com/2.jpg"}, qi) is False
    # Size conflict -> NOT recoverable
    assert is_recoverable_title_gap({"product_name": "Tea 250g", "image_url": "https://a.com/3.jpg"}, qi) is False
    # Clipart/logo title -> NOT recoverable
    assert is_recoverable_title_gap({"product_name": "Number 3 clipart", "image_url": "https://a.com/4.jpg"}, qi) is False

    # AI verdict contradiction guard
    assert ai_verdict_contradicts_query(
        AIVerificationResult(is_relevant=True, confidence=0.9, detected_brand="Kalimark"), qi
    ) is True
    assert ai_verdict_contradicts_query(
        AIVerificationResult(is_relevant=True, confidence=0.9, detected_brand="3 Roses", detected_size="250g"), qi
    ) is True
    assert ai_verdict_contradicts_query(
        AIVerificationResult(is_relevant=True, confidence=0.9, detected_brand="3 Roses", detected_size="100g"), qi
    ) is False


@pytest.mark.asyncio
async def test_search_filters_ai_rejected_and_recovers_title_gap(monkeypatch):
    assert MIN_RELEVANCE_THRESHOLD == 0.70
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    monkeypatch.setenv("AI_VERIFY_MAX_IMAGES", "5")
    monkeypatch.setenv("AI_VERIFY_MAX_RECOVERY", "2")

    svc = ImageSearchService()
    raw_candidates = [
        # Accepted by deterministic ranker, but AI detects unrelated/clipart
        {
            "product_name": "3 Roses 100g",
            "brand": None,
            "category": "General",
            "image_url": "https://img.example.com/fake_clipart.jpg",
            "source": "DDGS Images",
        },
        # Rejected by deterministic ranker due to sparse title, but genuine packaging
        {
            "product_name": "Tea Dust Pack",
            "brand": None,
            "category": "General",
            "image_url": "https://img.example.com/genuine_missing_title.jpg",
            "source": "DDGS Images",
        },
        # Contradictory brand -> must NEVER be recovered even if AI is positive
        {
            "product_name": "Red Label Tea 100g",
            "brand": "Red Label",
            "category": "General",
            "image_url": "https://img.example.com/red_label.jpg",
            "source": "DDGS Images",
        },
    ]

    svc.manager.search_all = AsyncMock(return_value=raw_candidates)
    import app.services.image_search as search_mod
    monkeypatch.setattr(search_mod, "score_image_quality", AsyncMock(return_value=0.9))

    async def fake_verify_batch(images, query, category, brand=None):
        out = []
        for img in images:
            u = img["image_url"]
            if "fake_clipart" in u:
                out.append(AIVerificationResult(
                    is_relevant=False, confidence=0.95, rejection_reason="clipart",
                    catalogue_quality="non_product", packaging_visible=False,
                ))
            else:
                out.append(AIVerificationResult(
                    is_relevant=True, confidence=0.92, detected_brand="3 Roses",
                    detected_product="Tea Dust", detected_size="100g",
                    packaging_visible=True, catalogue_quality="clean_packshot",
                ))
        return out

    ai_mgr = MagicMock()
    ai_mgr.is_enabled = True
    ai_mgr.verify_batch = AsyncMock(side_effect=fake_verify_batch)
    svc.manager.ai_manager = ai_mgr

    resp = await svc.search("3 roses 100g", limit=5, source_filter="DDGS Images")
    urls = [r.image_url for r in resp.results]
    assert "https://img.example.com/fake_clipart.jpg" not in urls
    assert "https://img.example.com/red_label.jpg" not in urls
    assert "https://img.example.com/genuine_missing_title.jpg" in urls
    assert resp.results[0].ai_verified is True
    assert resp.results[0].relevance >= 0.70


AI_FIELD_NAMES = (
    "ai_verified", "ai_confidence", "ai_product_match", "ai_brand_match",
    "ai_category_match", "ai_reasoning", "ai_detected_variant",
    "ai_detected_size", "ai_packaging_visible", "ai_catalogue_quality",
    "ai_rejection_reason",
)


def _accepted_candidates(n: int, prefix: str = "cand") -> list:
    return [
        {
            "product_name": f"3 Roses Dust Tea 100g packshot {i}",
            "brand": "3 Roses",
            "category": "Beverages and Snacks",
            "image_url": f"https://img.example.com/{prefix}_{i}.jpg",
            "source": "DDGS Images",
        }
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_ai_verification_disabled_leaves_all_ai_fields_null(monkeypatch):
    """AI_VERIFY_ON_SEARCH unset/false: no provider calls, every ai_* field stays None."""
    monkeypatch.delenv("AI_VERIFY_ON_SEARCH", raising=False)

    svc = ImageSearchService()
    svc.manager.search_all = AsyncMock(return_value=_accepted_candidates(3))
    import app.services.image_search as search_mod
    monkeypatch.setattr(search_mod, "score_image_quality", AsyncMock(return_value=0.9))

    ai_mgr = MagicMock()
    ai_mgr.is_enabled = True
    ai_mgr.verify_batch = AsyncMock()
    svc.manager.ai_manager = ai_mgr

    resp = await svc.search("3 roses 100g", limit=5, source_filter="DDGS Images")
    assert resp.results, "expected deterministic results without AI"
    ai_mgr.verify_batch.assert_not_called()
    for r in resp.results:
        for f in AI_FIELD_NAMES:
            assert getattr(r, f, "MISSING") is None, f"{f} should be None when AI disabled"


@pytest.mark.asyncio
async def test_ai_fields_populated_only_on_top_n_results(monkeypatch):
    """Enabled: verify_batch sees only AI_VERIFY_MAX_IMAGES targets; the rest keep null ai_*."""
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    monkeypatch.setenv("AI_VERIFY_MAX_IMAGES", "2")
    monkeypatch.setenv("AI_VERIFY_MAX_RECOVERY", "0")

    svc = ImageSearchService()
    svc.manager.search_all = AsyncMock(return_value=_accepted_candidates(4))
    import app.services.image_search as search_mod
    monkeypatch.setattr(search_mod, "score_image_quality", AsyncMock(return_value=0.9))

    async def fake_verify_batch(images, query, category, brand=None):
        return [
            AIVerificationResult(
                is_relevant=True, confidence=0.9, detected_brand="3 Roses",
                detected_product="Dust Tea", detected_size="100g",
                packaging_visible=True, catalogue_quality="clean_packshot",
            )
            for _ in images
        ]

    ai_mgr = MagicMock()
    ai_mgr.is_enabled = True
    ai_mgr.verify_batch = AsyncMock(side_effect=fake_verify_batch)
    svc.manager.ai_manager = ai_mgr

    resp = await svc.search("3 roses 100g", limit=5, source_filter="DDGS Images")
    assert len(resp.results) == 4
    ai_mgr.verify_batch.assert_awaited_once()
    sent = ai_mgr.verify_batch.await_args.kwargs["images"]
    assert len(sent) == 2

    for r in resp.results[:2]:
        assert r.ai_verified is True
        assert r.ai_confidence == 0.9
        assert r.ai_detected_size == "100g"
        assert r.ai_packaging_visible is True
        assert r.ai_catalogue_quality == "clean_packshot"
    for r in resp.results[2:]:
        for f in AI_FIELD_NAMES:
            assert getattr(r, f, "MISSING") is None, f"{f} should stay None beyond top-N"
