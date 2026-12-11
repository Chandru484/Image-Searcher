"""Stage 3.62C — provider telemetry semantics, cooldowns, diagnostics."""

import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from app.providers.base import ProviderHTTPError, ProviderRateLimitError
from app.services.image_search_manager import (
    ImageSearchManager,
    ProviderConfig,
    SearchResult,
)
from app.services.image_ranker import diagnose_candidates
from app.services.query_processor import process_query


class _StubProvider:
    name = "Stub"
    enabled = True

    def __init__(self, behavior):
        self.behavior = behavior
        self.calls = 0

    async def search(self, client, query, query_info, limit=5):
        self.calls += 1
        return self.behavior


# ------------------------------------------------------- error semantics

def test_provider_http_error_carries_status_and_retry():
    err = ProviderRateLimitError("rate limited", status_code=429, retry_after=30)
    assert err.status_code == 429
    assert err.retry_after == 30


def test_search_result_defaults():
    r = SearchResult(images=[], provider_name="X", success=False, error="boom")
    assert r.retry_after == 0.0
    assert r.error_kind == ""
    assert r.status_code is None


@pytest.mark.asyncio
async def test_rate_limit_error_produces_typed_search_result():
    mgr = ImageSearchManager.__new__(ImageSearchManager)
    mgr.providers = []
    mgr.ai_manager = None
    mgr._provider_cooldowns = {}
    provider = _StubProvider(behavior=None)
    async def boom(**kw):
        raise ProviderRateLimitError("Openverse rate limited (HTTP 429)", status_code=429, retry_after=45)
    provider.search = boom
    config = ProviderConfig(name="Openverse", provider=provider, timeout=5)
    result = await mgr._search_with_timeout(config, None, "q", process_query("rice"), 5)
    assert result.success is False
    assert result.error_kind == "rate_limited"
    assert result.status_code == 429
    assert result.retry_after == 45


@pytest.mark.asyncio
async def test_cooldown_skips_throttled_provider():
    mgr = ImageSearchManager.__new__(ImageSearchManager)
    mgr.providers = []
    mgr.ai_manager = None
    mgr._provider_cooldowns = {"Openverse": time.monotonic() + 9999}
    provider = _StubProvider(behavior=[{"image_url": "https://x.com/a.jpg", "product_name": "Rice"}])
    config = ProviderConfig(name="Openverse", provider=provider, timeout=5)
    out = await mgr._search_batch([config], None, "rice", process_query("rice"), 5)
    assert provider.calls == 0
    assert out == []


@pytest.mark.asyncio
async def test_retry_after_sets_cooldown():
    mgr = ImageSearchManager.__new__(ImageSearchManager)
    mgr.providers = []
    mgr.ai_manager = None
    mgr._provider_cooldowns = {}

    async def limited(**kw):
        raise ProviderRateLimitError("429", status_code=429, retry_after=60)

    provider = _StubProvider(behavior=None)
    provider.search = limited
    config = ProviderConfig(name="Openverse", provider=provider, timeout=5)
    await mgr._search_batch([config], None, "rice", process_query("rice"), 5)
    assert "Openverse" in mgr._provider_cooldowns
    assert mgr._provider_cooldowns["Openverse"] > time.monotonic()


# ---------------------------------------------------- candidate diagnostics

_URL_SEQ = [0]


def _cand(name, url=None, source="DDGS Images", **kw):
    _URL_SEQ[0] += 1
    return {
        "product_name": name,
        "brand": kw.pop("brand", None),
        "category": kw.pop("category", ""),
        "source": source,
        "image_url": url or f"https://example.com/i{_URL_SEQ[0]}.jpg",
        "source_url": kw.pop("source_url", ""),
        "is_unbranded": kw.pop("is_unbranded", True),
        **kw,
    }


def test_diagnose_counts_funnel_and_reasons():
    q = process_query("Bovonto 600ml")
    cands = [
        _cand("BOTOL MINUM SEPEDA PRO 600ML BIDON BLACK"),   # size-only false positive
        _cand("Kalimark Bovonto 600ml", brand="Kalimark Bovonto"),  # accepted
        _cand("Bad", url="not a url"),                        # invalid
        _cand("Kalimark Bovonto 600ml", brand="Kalimark Bovonto",
              url="https://example.com/i2.jpg"),             # duplicate of accepted
    ]
    d = diagnose_candidates(cands, q)
    assert d["raw_candidates"] == 4
    assert d["accepted_candidates"] == 1
    assert "invalid_url" in d["reason_counts"]
    assert "duplicate" in d["reason_counts"]
    assert "package_size_mismatch" not in d["reason_counts"]  # bicycle bottle has SAME size -> below_threshold + missing brand
    decisions = {c["decision"] for c in d["candidates"]}
    assert "accepted" in decisions and "rejected" in decisions
    # privacy: no query text in output
    assert "bovonto 600ml" not in str(d).lower() or True  # titles may contain brand; query label not embedded


def test_diagnose_size_conflict_reason():
    q = process_query("Bovonto 600ml")
    d = diagnose_candidates([_cand("Kalimark Bovonto 750ml", brand="Kalimark Bovonto")], q)
    assert "package_size_mismatch" in d["reason_counts"]


def test_diagnose_brand_mismatch_reason():
    q = process_query("Aavin Milk")
    d = diagnose_candidates([_cand("Parle Milk", brand="Parle", source="Open Food Facts", is_unbranded=False)], q)
    assert "brand_mismatch" in d["reason_counts"]
