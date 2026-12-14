"""Stage 3.71 — provider-mix-aware cache refresh tests."""
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.search import _cache_needs_provider_refresh


def _doc(sources, checked_at=None):
    return {
        "normalized_query": "surf excel liquid",
        "unbranded_only": False,
        "images": [
            {"image_url": f"https://x/{i}.jpg", "source": s, "relevance": 0.9}
            for i, s in enumerate(sources)
        ],
        "provider_mix_checked_at": checked_at,
    }


def test_ddgs_present_never_refreshes():
    doc = _doc(["DDGS Images", "Open Food Facts"])
    assert _cache_needs_provider_refresh(doc) is False


def test_fact_only_without_timestamp_refreshes():
    doc = _doc(["Open Products Facts", "Open Food Facts"])
    doc.pop("provider_mix_checked_at")
    assert _cache_needs_provider_refresh(doc) is True


def test_fact_only_fresh_check_does_not_refresh():
    doc = _doc(
        ["Open Products Facts"],
        checked_at=datetime.now(timezone.utc),
    )
    assert _cache_needs_provider_refresh(doc) is False


def test_fact_only_stale_check_refreshes(monkeypatch):
    monkeypatch.setenv("CACHE_PROVIDER_MIX_TTL_SECONDS", "60")
    doc = _doc(
        ["Open Products Facts"],
        checked_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    assert _cache_needs_provider_refresh(doc) is True


def test_empty_sources_refreshes():
    doc = _doc([])
    doc.pop("provider_mix_checked_at")
    assert _cache_needs_provider_refresh(doc) is True


def test_ddgs_unavailable_never_refreshes(monkeypatch):
    import app.providers.ddgs as ddgs_mod
    monkeypatch.setattr(ddgs_mod, "DDGS_AVAILABLE", False)
    doc = _doc(["Open Food Facts"])
    doc.pop("provider_mix_checked_at")
    assert _cache_needs_provider_refresh(doc) is False


def test_string_timestamp_parsed():
    doc = _doc(
        ["Open Food Facts"],
        checked_at=datetime.now(timezone.utc).isoformat(),
    )
    assert _cache_needs_provider_refresh(doc) is False


@pytest.mark.asyncio
async def test_endpoint_bypasses_stale_mix_cache(monkeypatch):
    """A fact-provider-only cached doc must not suppress a live DDGS search."""
    import app.api.search as api_search

    stale_doc = _doc(["Open Products Facts", "Open Food Facts"])
    stale_doc.update({
        "query": "surf excel liquid",
        "brand": "Surf Excel",
        "category": "Household Products",
    })

    monkeypatch.setattr(api_search, "is_mongo_connected", lambda: True)
    monkeypatch.setattr(api_search, "find_cached_search", lambda **kw: stale_doc)
    monkeypatch.setattr(api_search.ai_cache_verifier, "ai_verify_on_search", lambda: False)

    live_response = MagicMock()
    live_response.results = []
    live_response.model_dump.return_value = {"results": []}
    monkeypatch.setattr(
        api_search.search_service, "search", AsyncMock(return_value=live_response)
    )

    resp = await api_search.search_product_images(
        q="surf excel liquid", limit=5, category="all",
        unbranded=False, source=None,
    )
    api_search.search_service.search.assert_awaited_once()
    assert resp is live_response
