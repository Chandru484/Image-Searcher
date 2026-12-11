"""DDGS quality-first result policy.

Five results is a maximum, not a target. When DDGS produces at least one
acceptable image (relevant >= 0.70, valid URL, deduplicated), fallback
providers are skipped and the accepted DDGS images are returned as-is.
Fallback providers run only when DDGS produces zero acceptable images.
"""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

import app.services.image_search as search_mod
from app.database.mongodb import filter_cached_images
from app.services.image_ranker import rank_and_filter_results
from app.services.image_search import ImageSearchService
from app.services.image_search_manager import ImageSearchManager, ProviderConfig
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
        name=name, provider=provider, timeout=timeout, enabled=True, priority=priority
    )


def _manager(configs):
    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager.providers = configs
    manager.ai_manager = None
    return manager


def _client():
    return AsyncMock(spec=httpx.AsyncClient)


def _tomato(url, name="Tomato", source="DDGS Images"):
    return {
        "image_url": url,
        "product_name": name,
        "brand": None,
        "category": "Fruits and Vegetables",
        "source": source,
        "is_unbranded": True,
    }


def _facts(url, name="Tomato"):
    return _tomato(url, name=name, source="Open Food Facts")


def _ddgs_manager(ddgs_images, facts_images=None, extra=()):
    ddgs = FakeProvider(ddgs_images)
    facts = FakeProvider(facts_images or [])
    configs = [
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ]
    configs += list(extra)
    return _manager(configs), ddgs, facts


# ------------------------------------------------- partial DDGS counts

@pytest.mark.asyncio
async def test_ddgs_two_acceptable_returns_exactly_two():
    manager, ddgs, facts = _ddgs_manager(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(2)],
        facts_images=[_facts("https://example.com/f.jpg")],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert ddgs.calls == 1
    assert facts.calls == 0
    assert len(results) == 2
    assert all(r["source"] == "DDGS Images" for r in results)


@pytest.mark.asyncio
async def test_ddgs_three_acceptable_returns_exactly_three():
    manager, ddgs, facts = _ddgs_manager(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(3)],
        facts_images=[_facts("https://example.com/f.jpg")],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 0
    assert len(results) == 3


@pytest.mark.asyncio
async def test_ddgs_five_acceptable_returns_five():
    manager, ddgs, facts = _ddgs_manager(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(5)],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 0
    assert len(results) == 5


@pytest.mark.asyncio
async def test_ddgs_more_than_five_returns_all_raw_for_ranker():
    # The manager returns every accepted DDGS image; the ranker/quality
    # pipeline trims to the best five downstream.
    manager, ddgs, facts = _ddgs_manager(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(8)],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 0
    assert len(results) == 8
    assert all(r["source"] == "DDGS Images" for r in results)


# ------------------------------------------------- zero acceptable -> fallback

@pytest.mark.asyncio
async def test_ddgs_zero_results_runs_fallback():
    manager, ddgs, facts = _ddgs_manager([], facts_images=[_facts("https://example.com/f.jpg")])
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert ddgs.calls == 1
    assert facts.calls == 1
    assert any(r["image_url"] == "https://example.com/f.jpg" for r in results)


@pytest.mark.asyncio
async def test_ddgs_below_threshold_runs_fallback():
    manager, ddgs, facts = _ddgs_manager(
        [_tomato("https://example.com/bad.jpg", name="Toy Car")],
        facts_images=[_facts("https://example.com/f.jpg")],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 1
    assert any(r["source"] == "Open Food Facts" for r in results)


@pytest.mark.asyncio
async def test_ddgs_invalid_urls_run_fallback():
    # Relevant score but invalid URL syntax -> not acceptable.
    manager, ddgs, facts = _ddgs_manager(
        [_tomato("notaurl"), _tomato("ftp://example.com/x.jpg")],
        facts_images=[_facts("https://example.com/f.jpg")],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 1


@pytest.mark.asyncio
async def test_ddgs_error_runs_fallback():
    manager, ddgs, facts = _ddgs_manager(
        None, facts_images=[_facts("https://example.com/f.jpg")]
    )
    ddgs.error = RuntimeError("ddgs down")
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 1
    assert any(r["image_url"] == "https://example.com/f.jpg" for r in results)


# ------------------------------------------------- no fill from other providers

@pytest.mark.asyncio
async def test_fallback_images_not_appended_to_partial_ddgs():
    manager, ddgs, facts = _ddgs_manager(
        [_tomato("https://example.com/d1.jpg"), _tomato("https://example.com/d2.jpg")],
        facts_images=[_facts("https://example.com/f1.jpg"), _facts("https://example.com/f2.jpg"), _facts("https://example.com/f3.jpg")],
    )
    q = process_query("tomato")
    results = await manager.search_all(_client(), "tomato", q, limit=5)
    assert facts.calls == 0
    assert len(results) == 2
    assert all(r["source"] == "DDGS Images" for r in results)


# ------------------------------------------------- end-to-end via service

def _service_with(ddgs_images, facts_images):
    service = ImageSearchService()
    ddgs = FakeProvider(ddgs_images)
    facts = FakeProvider(facts_images)
    service.manager.providers = [
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
    ]
    return service, ddgs, facts


@pytest.mark.asyncio
async def test_service_returns_two_when_ddgs_has_two(monkeypatch):
    service, ddgs, facts = _service_with(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(2)],
        [_facts(f"https://example.com/f{i}.jpg") for i in range(4)],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert facts.calls == 0
    assert response.total_results == 2
    assert all(r.source == "DDGS Images" for r in response.results)


@pytest.mark.asyncio
async def test_service_caps_eight_ddgs_at_best_five(monkeypatch):
    service, ddgs, facts = _service_with(
        [_tomato(f"https://example.com/d{i}.jpg") for i in range(8)],
        [],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert response.total_results == 5
    assert len({r.image_url for r in response.results}) == 5
    assert all(r.source == "DDGS Images" for r in response.results)


@pytest.mark.asyncio
async def test_service_dedupes_ddgs_urls(monkeypatch):
    service, ddgs, facts = _service_with(
        [
            _tomato("https://example.com/same.jpg?utm_source=a"),
            _tomato("https://example.com/same.jpg?utm_source=b"),
            _tomato("https://example.com/other.jpg"),
        ],
        [_facts("https://example.com/f.jpg")],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    urls = [r.image_url for r in response.results]
    assert len(urls) == len(set(urls)) == 2
    assert facts.calls == 0


@pytest.mark.asyncio
async def test_service_empty_when_nothing_acceptable(monkeypatch):
    service, ddgs, facts = _service_with(
        [_tomato("https://example.com/bad.jpg", name="Toy Car")],
        [_facts("https://example.com/fbad.jpg", name="Toy Car")],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert response.total_results == 0
    assert response.results == []


# ------------------------------------------------- dragon fruit protection

def test_dragon_art_still_rejected_and_triggers_fallback():
    q = process_query("dragon fruit")
    art = _tomato(
        "https://example.com/art.jpg",
        name="Dragon Digital Download Animal Decor Wall Art Dragon Print",
    )
    fruit = _tomato("https://example.com/fruit.jpg", name="Fresh Dragon Fruit")
    ranked = rank_and_filter_results([art, fruit], q, limit=5)
    assert [r.product_name for r in ranked] == ["Fresh Dragon Fruit"]


@pytest.mark.asyncio
async def test_ddgs_dragon_art_only_runs_fallback():
    # Dragon artwork scores below threshold -> zero acceptable DDGS images,
    # so the fallback providers execute.
    manager, ddgs, facts = _ddgs_manager(
        [_tomato(
            "https://example.com/art.jpg",
            name="Dragon Digital Download Animal Decor Wall Art Dragon Print",
        )],
        facts_images=[_facts("https://example.com/f.jpg", name="Dragon Fruit")],
    )
    q = process_query("dragon fruit")
    results = await manager.search_all(_client(), "dragon fruit", q, limit=5)
    assert facts.calls == 1
    # The manager returns raw candidates; the ranker drops the artwork.
    kept = rank_and_filter_results(results, q, limit=5)
    assert [r.product_name for r in kept] == ["Dragon Fruit"]


# ------------------------------------------------- cached results policy

# ------------------------------------------- dead-DDGS rescue (fallback retry)

@pytest.mark.asyncio
async def test_all_dead_ddgs_images_trigger_fallback_retry(monkeypatch):
    # Two acceptable DDGS images suppress fallback in pass 1, but both fail
    # the display-time quality check (score 0.0 = dead). The service retries
    # once without DDGS so fallback providers can supply results.
    service, ddgs, facts = _service_with(
        [_tomato("https://example.com/dead1.jpg"), _tomato("https://example.com/dead2.jpg")],
        [_facts("https://example.com/f.jpg")],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.0 if "dead" in url else 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert ddgs.calls == 1  # DDGS is not re-queried on the rescue pass
    assert facts.calls == 1
    assert response.total_results == 1
    assert response.results[0].source == "Open Food Facts"


@pytest.mark.asyncio
async def test_partially_dead_ddgs_does_not_retry(monkeypatch):
    # One DDGS image survives the display check: no rescue, fallback stays off.
    service, ddgs, facts = _service_with(
        [_tomato("https://example.com/good.jpg"), _tomato("https://example.com/dead.jpg")],
        [_facts("https://example.com/f.jpg")],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.0 if "dead" in url else 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert facts.calls == 0
    assert response.total_results == 1
    assert response.results[0].source == "DDGS Images"


@pytest.mark.asyncio
async def test_rescue_returns_empty_when_fallback_also_dead(monkeypatch):
    service, ddgs, facts = _service_with(
        [_tomato("https://example.com/dead1.jpg")],
        [_facts("https://example.com/fdead.jpg")],
    )

    async def fake_score(client, url, timeout=6.0):
        return 0.0

    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)
    response = await service.search("tomato", limit=5)
    assert facts.calls == 1
    assert response.total_results == 0
    assert response.results == []


def test_cached_mixed_doc_trims_to_ddgs():
    q = process_query("Aavin Milk")
    images = [
        {
            "product_name": "Aavin Milk",
            "brand": None,
            "category": "General",
            "image_url": "https://example.com/ddgs.jpg",
            "source": "DDGS Images",
            "is_unbranded": True,
            "relevance": 0.99,
        },
        {
            "product_name": "Aavin Milk",
            "brand": "Aavin",
            "category": "Packaged Groceries",
            "image_url": "https://example.com/off.jpg",
            "source": "Open Food Facts",
            "is_unbranded": False,
            "relevance": 1.0,
        },
    ]
    kept = filter_cached_images(images, limit=5, query_info=q)
    assert [i["source"] for i in kept] == ["DDGS Images"]


def test_cached_facts_only_doc_keeps_results():
    q = process_query("Aavin Milk")
    images = [
        {
            "product_name": "Aavin Milk",
            "brand": "Aavin",
            "category": "Packaged Groceries",
            "image_url": f"https://example.com/off{i}.jpg",
            "source": "Open Food Facts",
            "is_unbranded": False,
            "relevance": 0.9,
        }
        for i in range(3)
    ]
    kept = filter_cached_images(images, limit=5, query_info=q)
    assert len(kept) == 3
