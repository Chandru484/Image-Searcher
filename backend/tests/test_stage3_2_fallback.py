import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest

import app.services.image_search_manager as mgr_mod
from app.services.image_search_manager import (
    ImageSearchManager,
    ProviderConfig,
    MIN_FREE_RESULTS,
)
from app.services.query_processor import process_query


class FakeProvider:
    def __init__(self, images=None, error=None, delay=0.0):
        self.images = images or []
        self.error = error
        self.delay = delay
        self.calls = 0

    async def search(self, client, query, query_info, limit=5):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return list(self.images)


def _config(name, provider, timeout=5.0, priority=0):
    return ProviderConfig(
        name=name,
        provider=provider,
        timeout=timeout,
        enabled=True,
        priority=priority,
    )


def _manager(configs):
    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager.providers = configs
    manager.ai_manager = None
    return manager


def _client():
    return AsyncMock(spec=httpx.AsyncClient)


def _tomato(url, name="Tomato"):
    return {
        "image_url": url,
        "product_name": name,
        "brand": None,
        "category": "Fruits and Vegetables",
        "source": "DDGS Images",
        "is_unbranded": True,
    }


# -------------------------------------------------- D6 normalized unique count

def test_relevant_count_dedupes_tracking_parameters():
    manager = _manager([])
    q = process_query("tomato")
    items = [
        _tomato("https://example.com/t.jpg?utm_source=a"),
        _tomato("https://example.com/t.jpg?utm_medium=b"),
    ]
    assert manager._relevant_count(items, q) == 1


def test_relevant_count_counts_distinct_urls():
    manager = _manager([])
    q = process_query("tomato")
    items = [
        _tomato("https://example.com/1.jpg"),
        _tomato("https://example.com/2.jpg"),
    ]
    assert manager._relevant_count(items, q) == 2


def test_relevant_count_ignores_unrelated_items():
    manager = _manager([])
    q = process_query("tomato")
    items = [_tomato("https://example.com/1.jpg", name="Toy Car")]
    assert manager._relevant_count(items, q) == 0


# ------------------------------------------------------------- fallback rules

@pytest.mark.asyncio
async def test_fallback_skipped_when_ddgs_has_acceptable_results():
    # Quality-first: one acceptable DDGS image is the final answer. Fallback
    # providers must not append results just to reach the limit of five.
    ddgs = FakeProvider([_tomato("https://example.com/ddgs.jpg")])
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ])
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert ddgs.calls == 1
    assert facts.calls == 0
    assert len(results) == 1
    assert results[0]["image_url"] == "https://example.com/ddgs.jpg"
    assert MIN_FREE_RESULTS == 3


@pytest.mark.asyncio
async def test_fallback_skipped_when_enough_unique_results():
    # DDGS must reach the requested limit before fallback stops.
    ddgs = FakeProvider([_tomato(f"https://example.com/{i}.jpg") for i in range(5)])
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ])
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert ddgs.calls == 1
    assert facts.calls == 0
    assert len(results) == 5


@pytest.mark.asyncio
async def test_fallback_runs_when_ddgs_has_no_acceptable_results(caplog):
    # DDGS items below the relevance threshold are not acceptable, so the
    # fallback providers still run.
    ddgs = FakeProvider([
        _tomato(f"https://example.com/{i}.jpg", name="Toy Car") for i in range(3)
    ])
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ])
    q = process_query("tomato")
    with caplog.at_level(logging.INFO, logger="store_image_finder.manager"):
        results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert ddgs.calls == 1
    assert facts.calls == 1
    assert len(results) == 4
    assert "Moving to fallback providers" in caplog.text


@pytest.mark.asyncio
async def test_deadline_skips_fallback_and_keeps_partial_results(caplog):
    # Relevant score but an invalid URL: not acceptable, so the fallback
    # phase is entered and the deadline check still applies.
    ddgs = FakeProvider([_tomato("notaurl")])
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ])
    q = process_query("tomato")
    past_deadline = asyncio.get_running_loop().time() - 1
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        results = await manager.search_all(
            _client(), "tomato", q, limit=5, deadline=past_deadline
        )
    assert facts.calls == 0
    assert len(results) == 1
    assert "fallback_skipped" in caplog.text
    assert '"reason": "deadline"' in caplog.text


# ------------------------------------------------------ D8 timeout handling

@pytest.mark.asyncio
async def test_ddgs_timeout_is_reported_and_fallback_runs():
    ddgs = FakeProvider(error=asyncio.TimeoutError())
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    manager = _manager([
        _config("DDGS Images", ddgs, timeout=0.2, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ])
    q = process_query("tomato")
    result = await manager._search_with_timeout(
        _config("DDGS Images", FakeProvider(error=asyncio.TimeoutError()), timeout=0.2),
        _client(),
        "tomato",
        q,
        limit=5,
    )
    assert result.success is False
    assert "Timeout" in (result.error or "")

    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 1
    assert any(r["image_url"] == "https://example.com/facts.jpg" for r in results)


@pytest.mark.asyncio
async def test_provider_timeout_keeps_total_search_bounded():
    slow = FakeProvider([_tomato("https://example.com/slow.jpg")], delay=5.0)
    manager = _manager([_config("DDGS Images", slow, timeout=0.05, priority=1)])
    q = process_query("tomato")
    loop = asyncio.get_running_loop()
    start = loop.time()
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    elapsed = loop.time() - start
    assert results == []
    assert elapsed < 1.0


@pytest.mark.asyncio
async def test_cancellation_does_not_leave_running_tasks():
    slow = FakeProvider([_tomato("https://example.com/slow.jpg")], delay=5.0)
    manager = _manager([_config("DDGS Images", slow, timeout=5.0, priority=1)])
    q = process_query("tomato")
    task = asyncio.create_task(manager.search_all(_client(), "tomato", q, limit=5))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    pending = [
        t for t in asyncio.all_tasks()
        if t is not asyncio.current_task() and not t.done()
    ]
    assert pending == []


# ------------------------------------------------------------ D9 telemetry

@pytest.mark.asyncio
async def test_provider_success_and_failure_telemetry(caplog):
    good = FakeProvider([_tomato("https://example.com/good.jpg")])
    bad = FakeProvider(error=RuntimeError("provider down"))
    manager = _manager([
        _config("DDGS Images", good, priority=1),
        _config("Open Food Facts", bad, priority=2),
    ])
    q = process_query("tomato")
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        await manager._search_batch(
            manager.providers, _client(), "tomato", q, limit=5
        )
    text = caplog.text
    assert '"provider": "DDGS Images"' in text
    assert '"success": true' in text
    assert '"provider": "Open Food Facts"' in text
    assert '"success": false' in text
    assert "provider down" in text


@pytest.mark.asyncio
async def test_tavily_disabled_is_never_called(caplog):
    tavily = FakeProvider([_tomato("https://example.com/tavily.jpg")])
    manager = _manager([
        _config("DDGS Images", FakeProvider([]), priority=1),
        _config("Tavily Images", tavily, priority=6),
    ])
    q = process_query("tomato")
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(mgr_mod, "TAVILY_ENABLED", False)
            await manager.search_all(_client(), "tomato", q, limit=5)
    assert tavily.calls == 0
    assert '"reason": "disabled"' in caplog.text


@pytest.mark.asyncio
async def test_cache_telemetry_fields(caplog):
    from app.services.telemetry import log_search_event

    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        log_search_event("cache", query="tomato", status="hit", limit=1, results=1)
    assert '"event": "cache"' in caplog.text
    assert '"status": "hit"' in caplog.text
