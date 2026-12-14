"""Stage 3.68 — SearXNG optional provider and DDGS reliability tests."""
import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from app.providers import ddgs as ddgs_mod
from app.providers.base import ProviderHTTPError, ProviderRateLimitError
from app.providers.ddgs import DDGSImageProvider
from app.providers.searxng import SearXNGImageProvider, searxng_configured
from app.services.image_search_manager import ImageSearchManager
from app.services.query_processor import process_query


def _run(coro):
    return asyncio.run(coro)


def test_searxng_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SEARXNG_ENABLED", raising=False)
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    assert searxng_configured() is False


def test_searxng_configured_requires_both_flag_and_url(monkeypatch):
    monkeypatch.setenv("SEARXNG_ENABLED", "true")
    monkeypatch.setenv("SEARXNG_URL", "")
    assert searxng_configured() is False

    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8889")
    assert searxng_configured() is True


def test_searxng_parses_and_validates_downloads(monkeypatch):
    monkeypatch.setenv("SEARXNG_ENABLED", "true")
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8889")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Parle-G 100g Biscuit Pack",
                            "img_src": "https://cdn.example.com/parleg.jpg",
                            "thumbnail_src": "https://cdn.example.com/parleg_thumb.jpg",
                            "url": "https://retailer.example.com/parle-g-100g",
                            "engines": ["bing images"],
                        },
                        {
                            "title": "Broken image",
                            "img_src": "https://cdn.example.com/broken.jpg",
                            "url": "https://retailer.example.com/broken",
                            "engines": ["bing images"],
                        },
                    ]
                },
            )
        if request.url.path == "/parleg.jpg":
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xff\xe0" * 50)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    provider = SearXNGImageProvider(base_url="http://127.0.0.1:8889", validate_downloads=True)
    qinfo = process_query("Parle-G 100g")

    async def _go():
        async with httpx.AsyncClient(transport=transport) as client:
            return await provider.search(client, "Parle-G 100g", qinfo, limit=5)

    results = _run(_go())
    assert len(results) == 1
    item = results[0]
    assert item["image_url"] == "https://cdn.example.com/parleg.jpg"
    assert item["thumbnail_url"] == "https://cdn.example.com/parleg_thumb.jpg"
    assert item["source_url"] == "https://retailer.example.com/parle-g-100g"
    assert item["source"] == "SearXNG Images"
    assert item["creator"] == "bing images"


def test_searxng_rate_limit_raises_typed_error():
    transport = httpx.MockTransport(lambda req: httpx.Response(429, headers={"Retry-After": "12"}))
    provider = SearXNGImageProvider(base_url="http://127.0.0.1:8889", validate_downloads=False)
    qinfo = process_query("Oreo")

    async def _go():
        async with httpx.AsyncClient(transport=transport) as client:
            return await provider.search(client, "Oreo", qinfo, limit=5)

    with pytest.raises(ProviderRateLimitError) as exc_info:
        _run(_go())
    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 12.0


def test_manager_preserves_frozen_provider_order(monkeypatch):
    monkeypatch.delenv("SEARXNG_ENABLED", raising=False)
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    mgr = ImageSearchManager()
    qinfo = process_query("Parle-G 100g")
    names = [c.name for c in mgr.get_providers_for_category(qinfo)]
    assert names[0] == "DDGS Images"
    assert "SearXNG Images" not in names
    assert names[-1] == "Tavily Images"


def test_ddgs_rate_limit_raises_provider_rate_limit_error(monkeypatch):
    class RatelimitException(Exception):
        pass

    class FakeRateLimitedDDGS:
        def __init__(self, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def images(self, query, max_results=10, **kwargs):
            raise RatelimitException("202 Ratelimit")

    monkeypatch.setattr(ddgs_mod, "DDGS", FakeRateLimitedDDGS)
    monkeypatch.setenv("DDGS_COOLDOWN_SECONDS", "45")
    provider = DDGSImageProvider(timeout=5.0)
    provider._min_interval = 0.0
    monkeypatch.setattr(ddgs_mod.asyncio, "sleep", AsyncMock())

    qinfo = process_query("Parle-G 100g")

    async def _go():
        async with httpx.AsyncClient() as client:
            return await provider.search(client, "Parle-G 100g", qinfo, limit=5)

    with pytest.raises(ProviderRateLimitError) as exc_info:
        _run(_go())
    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 45.0
