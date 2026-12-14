"""Stage 3.67 — AI provider infra-error fallback regression tests.

Groq 429s produced is_relevant=False results that the manager treated as
final verdicts, so Gemini was never tried. infra_error marks provider-side
failures so verify_image falls through to the next provider.
"""
import pytest

from app.providers.ai_base import AIVerificationResult, AIProviderManager


class _StubProvider:
    name = "Stub"

    def __init__(self, result):
        self._result = result
        self.calls = 0

    @property
    def is_available(self):
        return True

    async def verify_image(self, image_url, query, category, brand=None):
        self.calls += 1
        return self._result


def _mgr(p1, p2):
    m = AIProviderManager()
    m.providers = [p1, p2]
    m._enabled = True
    return m


@pytest.mark.asyncio
async def test_infra_error_falls_through_to_next_provider():
    bad = _StubProvider(AIVerificationResult(
        is_relevant=False, confidence=0.0,
        reasoning="API error: 429", infra_error=True))
    good = _StubProvider(AIVerificationResult(
        is_relevant=True, confidence=0.95, reasoning="packshot confirmed"))
    m = _mgr(bad, good)
    res = await m.verify_image("https://x/img.jpg", "Aachi chilli powder", "spices")
    assert res is not None and res.is_relevant is True
    assert bad.calls == 1 and good.calls == 1


@pytest.mark.asyncio
async def test_real_negative_verdict_does_not_fall_through():
    neg = _StubProvider(AIVerificationResult(
        is_relevant=False, confidence=0.9, reasoning="wrong product"))
    good = _StubProvider(AIVerificationResult(
        is_relevant=True, confidence=0.9))
    m = _mgr(neg, good)
    res = await m.verify_image("https://x/img.jpg", "q", "c")
    assert res is not None and res.is_relevant is False
    assert good.calls == 0  # genuine assessment is authoritative


@pytest.mark.asyncio
async def test_all_infra_errors_returns_none():
    bad1 = _StubProvider(AIVerificationResult(
        is_relevant=False, confidence=0.0, reasoning="timeout", infra_error=True))
    bad2 = _StubProvider(AIVerificationResult(
        is_relevant=False, confidence=0.0, reasoning="API error: 500", infra_error=True))
    m = _mgr(bad1, bad2)
    res = await m.verify_image("https://x/img.jpg", "q", "c")
    assert res is None


def test_infra_error_defaults_false():
    r = AIVerificationResult(is_relevant=False, confidence=0.0)
    assert r.infra_error is False
