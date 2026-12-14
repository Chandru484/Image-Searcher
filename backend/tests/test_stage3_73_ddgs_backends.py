"""Stage 3.73 — DDGS per-backend fallback tests."""
import asyncio

import pytest

import app.providers.ddgs as ddgs_mod
from app.providers.ddgs import DDGSImageProvider
from app.services.query_processor import process_query


def _run(coro):
    return asyncio.run(coro)


def _qi(q="amul butter 100g"):
    return process_query(q)


class FakeDDGS:
    """images() behavior per backend; records call order."""
    calls = []
    plan = {}

    def __init__(self, timeout=10, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def images(self, query, max_results=10, region="us-en", backend="auto", **kw):
        FakeDDGS.calls.append(backend)
        behavior = FakeDDGS.plan.get(backend, "ok")
        if behavior == "error":
            raise RuntimeError("engine blocked")
        if behavior == "empty":
            raise ddgs_mod.DDGSException("No results found.") if hasattr(ddgs_mod, "DDGSException") else RuntimeError("empty")
        return [
            {"title": "Amul Butter 100g", "image": "https://x/1.jpg",
             "thumbnail": "https://x/1.jpg", "url": "https://x/page"}
        ]


@pytest.fixture
def provider(monkeypatch):
    FakeDDGS.calls = []
    FakeDDGS.plan = {}
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    monkeypatch.setenv("DDGS_BACKENDS", "auto,bing,duckduckgo")
    monkeypatch.setenv("DDGS_REGION", "us-en")
    # Stage 3.74: isolate backend-fallback behavior from query variants.
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "1")
    return DDGSImageProvider(timeout=15.0)


def test_first_backend_success_no_retries(provider):
    res = _run(provider.search(None, "amul butter 100g", _qi(), limit=5))
    assert len(res) == 1
    assert FakeDDGS.calls == ["auto"]


def test_auto_failure_falls_back_to_bing(provider):
    FakeDDGS.plan = {"auto": "error", "bing": "ok"}
    res = _run(provider.search(None, "amul butter 100g", _qi(), limit=5))
    assert len(res) == 1
    assert FakeDDGS.calls == ["auto", "bing"]


def test_all_backends_fail_raises_last(provider):
    FakeDDGS.plan = {"auto": "error", "bing": "error", "duckduckgo": "error"}
    with pytest.raises(Exception):
        _run(provider.search(None, "amul butter 100g", _qi(), limit=5))
    assert FakeDDGS.calls == ["auto", "bing", "duckduckgo"]


def test_results_dedup_across_backends(monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.calls = []
    FakeDDGS.plan = {}
    monkeypatch.setenv("DDGS_BACKENDS", "bing,duckduckgo")
    monkeypatch.setenv("DDGS_REGION", "us-en")
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "1")
    p = DDGSImageProvider(timeout=15.0)
    res = _run(p.search(None, "amul butter 100g", _qi(), limit=5))
    assert len(res) == 1
    assert FakeDDGS.calls == ["bing"]  # first non-empty wins, no need for second


def test_ddgs_timeout_env_used(provider, monkeypatch):
    seen = {}

    class SpyDDGS(FakeDDGS):
        def __init__(self, timeout=10, **kw):
            seen["timeout"] = timeout

    monkeypatch.setattr(ddgs_mod, "DDGS", SpyDDGS)
    monkeypatch.setenv("DDGS_TIMEOUT", "7")
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "1")
    p = DDGSImageProvider(timeout=15.0)
    _run(p.search(None, "amul butter 100g", _qi(), limit=5))
    assert seen["timeout"] == 7
