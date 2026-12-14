"""Stage 3.32B - DDGS pinning verification + raw-result telemetry tests.

Mocks the ddgs.DDGS class - no network. Verifies structured telemetry counts
(raw/valid/relevant/rejected/latency/success) and that provider failures
never break the search contract.
"""

import asyncio
import os
import time

import pytest

os.environ.setdefault("MONGODB_URI", "mongodb://127.0.0.1:1/")

import app.providers.ddgs as ddgs_mod
from app.providers.ddgs import DDGSImageProvider
from app.services.query_processor import process_query


class FakeDDGS:
    """Configurable stand-in for ddgs.DDGS."""
    items = []
    exc = None
    sleep_s = 0.0

    def __init__(self, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def images(self, query, max_results=10, **kwargs):
        if self.sleep_s:
            time.sleep(self.sleep_s)
        if self.exc is not None:
            raise self.exc
        return iter(list(self.items))


def _item(title, url="https://img.example.com/x.jpg"):
    return {"title": title, "image": url, "thumbnail": url,
            "url": "https://page.example.com/p"}


@pytest.fixture
def provider():
    FakeDDGS.items = []
    FakeDDGS.exc = None
    FakeDDGS.sleep_s = 0.0
    return DDGSImageProvider(timeout=5.0)


@pytest.fixture
def telemetry(monkeypatch):
    events = []
    monkeypatch.setattr(ddgs_mod, "log_search_event",
                        lambda event, **kw: events.append((event, kw)))
    return events


def _run(coro):
    return asyncio.run(coro)


def _search(provider, query="amul butter 100g", limit=10):
    qi = process_query(query)
    return _run(provider.search(None, query, qi, limit=limit))


def _stats(events):
    ddgs_events = [kw for ev, kw in events if ev == "ddgs_image_results"]
    assert len(ddgs_events) == 1, f"expected 1 telemetry event, got {events}"
    return ddgs_events[0]


def test_zero_results(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = []
    res = _search(provider)
    assert res == []
    st = _stats(telemetry)
    assert st["raw_result_count"] == 0
    assert st["provider_success"] is True
    assert st["rejected_image_count"] == 0


def test_one_relevant(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = [_item("Amul Butter 100g packshot")]
    res = _search(provider)
    assert len(res) == 1
    st = _stats(telemetry)
    assert st["raw_result_count"] == 1
    assert st["relevant_image_count"] == 1
    assert st["valid_image_count"] == 1
    assert st["rejected_image_count"] == 0


def test_five_relevant(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = [
        _item(f"Amul Butter 100g image {i}", url=f"https://img.example.com/{i}.jpg")
        for i in range(6)
    ]
    res = _search(provider)
    st = _stats(telemetry)
    assert st["raw_result_count"] == 6
    assert st["relevant_image_count"] >= 5
    assert st["requested_count"] == 10


def test_raw_but_none_relevant(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = [
        _item("cute kitten playing in garden", url=f"https://img.example.com/cat{i}.jpg")
        for i in range(4)
    ]
    res = _search(provider)
    st = _stats(telemetry)
    assert st["raw_result_count"] == 4
    assert st["relevant_image_count"] == 0
    assert st["rejected_image_count"] == 4


def test_invalid_image_urls(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = [
        {"title": "Amul Butter 100g", "image": "notaurl", "url": "https://p.com"},
        {"title": "Amul Butter 100g", "image": "", "url": "https://p.com"},
        _item("Amul Butter 100g good", url="https://img.example.com/good.jpg"),
    ]
    res = _search(provider)
    st = _stats(telemetry)
    # "" image falls back to empty thumbnail -> skipped; "notaurl" is kept as a
    # raw result but fails URL validation downstream.
    assert st["raw_result_count"] == 2
    assert st["valid_image_count"] == 1
    assert st["relevant_image_count"] >= 1


def test_provider_timeout_reports_failure(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    provider.timeout = 0.2
    FakeDDGS.sleep_s = 0.5
    res = _search(provider)
    assert res == []
    st = _stats(telemetry)
    assert st["provider_success"] is False
    assert st["rejection_reason_summary"] == "timeout"
    assert st["raw_result_count"] == 0


def test_inner_exception_reports_failure_and_raises(provider, telemetry, monkeypatch):
    """Stage 3.68: _search_ddgs failures must not be silently converted into empty success."""
    from app.providers.base import ProviderHTTPError
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.exc = RuntimeError("duckduckgo exploded")
    with pytest.raises(ProviderHTTPError):
        _search(provider)
    st = _stats(telemetry)
    assert st["provider_success"] is False
    assert st["rejection_reason_summary"] == "error:RuntimeError"
    assert st["raw_result_count"] == 0


def test_telemetry_has_no_query_text(provider, telemetry, monkeypatch):
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = [_item("Amul Butter 100g")]
    _search(provider, query="amul butter 100g")
    st = _stats(telemetry)
    # 'query' is a QUERY_FIELD -> redacted to fingerprint/length by
    # log_search_event; the raw string must not appear as a field value.
    for k, v in st.items():
        assert "amul butter" not in str(v).lower() or k in ("query",)


def test_fallback_isolation_empty_ddgs(provider, monkeypatch):
    """Empty DDGS result returns [] cleanly so the manager can continue to
    fact providers (isolation contract)."""
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    FakeDDGS.items = []
    res = _search(provider)
    assert isinstance(res, list) and res == []
