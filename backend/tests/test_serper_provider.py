"""Stage 3.65 — Serper Google Images provider tests (mocked HTTP)."""

import json
import os

import httpx
import pytest

from app.providers.base import ProviderHTTPError, ProviderRateLimitError
from app.providers.serper import SerperImageProvider, serper_configured
from app.services.query_processor import process_query


def _qi(query="Bovonto 600ml"):
    return process_query(query)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _payload(n=3):
    return {
        "images": [
            {
                "title": f"Bovonto product {i}",
                "imageUrl": f"https://img{i}.example.com/p{i}.jpg",
                "thumbnailUrl": f"https://img{i}.example.com/t{i}.jpg",
                "link": f"https://shop{i}.example.com/item{i}",
                "source": f"shop{i}.example.com",
                "position": i + 1,
            }
            for i in range(n)
        ]
    }


@pytest.fixture
def enabled_env(monkeypatch):
    monkeypatch.setenv("SERPER_ENABLED", "true")
    monkeypatch.setenv("SERPER_API_KEY", "test-key-123")
    monkeypatch.setenv("SERPER_MAX_QUERIES_PER_RUN", "3")


# ------------------------------------------------------------- gating

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SERPER_ENABLED", raising=False)
    monkeypatch.setenv("SERPER_API_KEY", "k")
    assert not serper_configured()


def test_missing_key_not_configured(monkeypatch):
    monkeypatch.setenv("SERPER_ENABLED", "true")
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    assert not serper_configured()


def test_enabled_with_key(monkeypatch):
    monkeypatch.setenv("SERPER_ENABLED", "true")
    monkeypatch.setenv("SERPER_API_KEY", "k")
    assert serper_configured()


@pytest.mark.asyncio
async def test_search_returns_empty_when_disabled(monkeypatch):
    monkeypatch.delenv("SERPER_ENABLED", raising=False)
    p = SerperImageProvider(api_key="k")
    assert await p.search(_client(lambda r: httpx.Response(200)), "q", _qi()) == []


# ------------------------------------------------------------- happy path

@pytest.mark.asyncio
async def test_valid_response_normalized(enabled_env):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-api-key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_payload(3))

    p = SerperImageProvider()
    out = await p.search(_client(handler), "Bovonto 600ml", _qi(), limit=5)
    assert len(out) == 3
    assert out[0]["image_url"] == "https://img0.example.com/p0.jpg"
    assert out[0]["thumbnail_url"] == "https://img0.example.com/t0.jpg"
    assert out[0]["source_url"] == "https://shop0.example.com/item0"
    assert out[0]["source"] == "Serper Images"
    assert seen["url"].startswith("https://google.serper.dev/images")
    assert seen["key"] == "test-key-123"
    assert seen["body"]["gl"] == "in"
    assert "bovonto" in seen["body"]["q"].lower()


@pytest.mark.asyncio
async def test_dedupes_and_skips_empty_urls(enabled_env):
    payload = _payload(3)
    payload["images"].append(dict(payload["images"][0]))  # exact dupe
    payload["images"].append({"title": "no url", "link": "https://x.com"})

    def handler(request):
        return httpx.Response(200, json=payload)

    p = SerperImageProvider()
    out = await p.search(_client(handler), "q", _qi(), limit=10)
    assert len(out) == 3


@pytest.mark.asyncio
async def test_malformed_json_returns_empty(enabled_env):
    def handler(request):
        return httpx.Response(200, content=b"not json{")

    p = SerperImageProvider()
    assert await p.search(_client(handler), "q", _qi()) == []


@pytest.mark.asyncio
async def test_missing_images_key_returns_empty(enabled_env):
    def handler(request):
        return httpx.Response(200, json={"organic": []})

    p = SerperImageProvider()
    assert await p.search(_client(handler), "q", _qi()) == []


# ------------------------------------------------------------- errors

@pytest.mark.asyncio
async def test_rate_limit_raises_typed_error(enabled_env):
    def handler(request):
        return httpx.Response(429, headers={"retry-after": "30"})

    p = SerperImageProvider()
    with pytest.raises(ProviderRateLimitError) as ei:
        await p.search(_client(handler), "q", _qi())
    assert ei.value.status_code == 429
    assert ei.value.retry_after == 30.0


@pytest.mark.asyncio
async def test_server_error_raises_typed_error(enabled_env):
    def handler(request):
        return httpx.Response(503)

    p = SerperImageProvider()
    with pytest.raises(ProviderHTTPError) as ei:
        await p.search(_client(handler), "q", _qi())
    assert ei.value.status_code == 503


@pytest.mark.asyncio
async def test_client_error_returns_empty(enabled_env):
    def handler(request):
        return httpx.Response(403, json={"message": "forbidden"})

    p = SerperImageProvider()
    assert await p.search(_client(handler), "q", _qi()) == []


@pytest.mark.asyncio
async def test_timeout_returns_empty(enabled_env, monkeypatch):
    async def slow(request):
        raise httpx.TimeoutException("slow")

    p = SerperImageProvider(timeout=0.01)
    assert await p.search(_client(slow), "q", _qi()) == []


# ------------------------------------------------------------- budget

@pytest.mark.asyncio
async def test_budget_exhaustion_stops_requests(enabled_env):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=_payload(1))

    p = SerperImageProvider(max_queries=2)
    qi = _qi()
    for _ in range(3):
        await p.search(_client(handler), "q", qi)
    assert len(calls) == 2
    assert p.budget_exhausted
    assert p._queries_used == 2


@pytest.mark.asyncio
async def test_failed_http_call_still_consumes_budget(enabled_env):
    def handler(request):
        return httpx.Response(403)

    p = SerperImageProvider(max_queries=1)
    await p.search(_client(handler), "q", _qi())
    assert p.budget_exhausted
