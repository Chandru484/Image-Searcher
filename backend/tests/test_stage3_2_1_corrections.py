import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest

import app.database.mongodb as mongodb
import app.services.image_search as search_mod
import app.services.telemetry as telemetry_mod
from app.database.mongodb import filter_cached_images
from app.services.image_ranker import calculate_relevance
from app.services.image_search_manager import ImageSearchManager, ProviderConfig
from app.services.query_processor import process_query
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def _branded(name, brand, category="Packaged Groceries", source="Open Food Facts"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": False,
    }


def _plain(name, category="Fruits and Vegetables", url="https://example.com/x.jpg"):
    return {
        "product_name": name,
        "brand": None,
        "category": category,
        "source": "DDGS Images",
        "image_url": url,
        "is_unbranded": True,
    }


# ------------------------------------------- Step 1: branded product identity

@pytest.mark.parametrize(
    "query, title, brand, category, accepted",
    [
        ("Aavin Milk", "Aavin Milk", "Aavin", "Packaged Groceries", True),
        ("Aavin Milk", "Aavin Milk 500ml", "Aavin", "Packaged Groceries", True),
        ("Aavin Milk", "Aavin Curd", "Aavin", "Packaged Groceries", False),
        ("Aavin Milk", "Aavin Ghee", "Aavin", "Packaged Groceries", False),
        ("Aavin Milk", "Aavin Milk Powder", "Aavin", "Packaged Groceries", False),
        ("Aavin Milk", "Parle Milk", "Parle", "Packaged Groceries", False),
        ("Aavin Milk", "Aavin Kulfi", "Aavin", "Beverages and Snacks", False),
        ("Amul Milk", "Amul Butter", "Amul", "Packaged Groceries", False),
        ("Aavin Milk Powder", "Aavin Milk Powder", "Aavin", "Packaged Groceries", True),
        ("Aavin Curd", "Aavin Curd", "Aavin", "Packaged Groceries", True),
    ],
)
def test_branded_product_identity(query, title, brand, category, accepted):
    q = process_query(query)
    relevance, match_type = calculate_relevance(
        _branded(title, brand, category=category), q
    )
    assert is_relevant_score(relevance) is accepted, (query, title, relevance, match_type)


def test_unknown_brand_milk_is_rejected_without_brand_evidence():
    # Stage 3.62B: a branded query requires affirmative brand evidence; a
    # brandless "Milk 500ml" cannot be verified as Aavin and is rejected.
    q = process_query("Aavin Milk")
    relevance, _ = calculate_relevance(
        {
            "product_name": "Milk 500ml",
            "brand": None,
            "category": "Packaged Groceries",
            "source": "Open Food Facts",
            "image_url": "https://example.com/x.jpg",
            "is_unbranded": False,
        },
        q,
    )
    assert not is_relevant_score(relevance)


def test_unknown_brand_wrong_product_is_rejected():
    q = process_query("Aavin Milk")
    relevance, _ = calculate_relevance(
        {
            "product_name": "Curd 500g",
            "brand": None,
            "category": "Packaged Groceries",
            "source": "Open Food Facts",
            "image_url": "https://example.com/x.jpg",
            "is_unbranded": False,
        },
        q,
    )
    assert not is_relevant_score(relevance)


def test_brand_match_alone_never_creates_exact_match():
    q = process_query("Aavin Milk")
    relevance, match_type = calculate_relevance(
        _branded("Aavin Curd", "Aavin"), q
    )
    assert match_type != "exact_product"
    assert relevance < MIN_RELEVANCE_THRESHOLD


# ------------------------------------- Step 2: reverse product-form matching

@pytest.mark.parametrize(
    "query, title, accepted",
    [
        ("fresh turmeric", "Fresh Turmeric Root", True),
        ("fresh turmeric", "Turmeric Powder", False),
        ("turmeric powder", "Turmeric Powder", True),
        ("turmeric powder", "Fresh Turmeric Root", False),
        ("tomato ketchup", "Tomato Ketchup", True),
        ("potato chips", "Potato Chips", True),
    ],
)
def test_product_form_intent(query, title, accepted):
    q = process_query(query)
    relevance, _ = calculate_relevance(_plain(title, category="Packaged Groceries"), q)
    assert is_relevant_score(relevance) is accepted, (query, title, relevance)


def test_packaging_variation_keeps_branded_match():
    q = process_query("Aavin Milk")
    relevance, _ = calculate_relevance(
        _branded("Aavin Milk 1L Tetra Pack", "Aavin"), q
    )
    assert is_relevant_score(relevance)


# ----------------------------------------------- Step 3: partial results

class FakeProvider:
    def __init__(self, images=None, delay=0.0, error=None):
        self.images = images or []
        self.delay = delay
        self.error = error
        self.calls = 0

    async def search(self, client, query, query_info, limit=5):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return list(self.images)


def _config(name, provider, priority=0, timeout=5.0):
    return ProviderConfig(
        name=name, provider=provider, timeout=timeout, enabled=True, priority=priority
    )


def _manager(configs):
    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager.providers = configs
    manager.ai_manager = None
    return manager


def _tomato(url):
    return _plain("Tomato", url=url)


async def _no_pending_tasks():
    await asyncio.sleep(0)
    return [
        t for t in asyncio.all_tasks()
        if t is not asyncio.current_task() and not t.done()
    ]


@pytest.mark.asyncio
async def test_completed_ddgs_phase_survives_later_phase_cancel():
    # The DDGS image is below the relevance threshold, so it is not
    # acceptable and the fallback providers still run.
    ddgs = FakeProvider([_plain("Toy Car", url="https://example.com/ddgs.jpg")])
    facts = FakeProvider([_tomato("https://example.com/facts.jpg")])
    slow = FakeProvider([_tomato("https://example.com/slow.jpg")], delay=10)
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
        _config("Openverse", slow, priority=3),
    ])
    q = process_query("tomato")
    collected = []
    task = asyncio.create_task(
        manager.search_all(
            AsyncMock(spec=httpx.AsyncClient), "tomato", q, limit=5, collected=collected
        )
    )
    for _ in range(200):
        if len(collected) >= 2:
            break
        await asyncio.sleep(0.01)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    urls = [item["image_url"] for item in collected]
    assert "https://example.com/ddgs.jpg" in urls
    assert "https://example.com/facts.jpg" in urls
    assert "https://example.com/slow.jpg" not in urls
    assert await _no_pending_tasks() == []


@pytest.mark.asyncio
async def test_outer_timeout_returns_completed_phase_results(monkeypatch):
    monkeypatch.setattr(search_mod, "SEARCH_TIMEOUT", 0.05)
    monkeypatch.setattr(search_mod, "SEARCH_TIMEOUT_GRACE_SECONDS", 0.01)

    async def fake_quality(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(search_mod, "score_image_quality", fake_quality)
    item = _tomato("https://example.com/partial.jpg")

    class FakeManager:
        async def search_all(
            self, client, query, query_info, limit=5, unbranded_only=False,
            source_filter=None, tavily_budget=None, deadline=None, collected=None,
            exclude_ddgs=False,
        ):
            collected.append(dict(item))
            await asyncio.sleep(5)
            return [dict(item)]

    service = search_mod.ImageSearchService()
    service.manager = FakeManager()
    response = await service.search("tomato", limit=5)

    assert [r.image_url for r in response.results] == ["https://example.com/partial.jpg"]
    assert response.total_results == 1


@pytest.mark.asyncio
async def test_ddgs_timeout_before_results_is_safe(monkeypatch):
    monkeypatch.setattr(search_mod, "SEARCH_TIMEOUT", 0.05)
    monkeypatch.setattr(search_mod, "SEARCH_TIMEOUT_GRACE_SECONDS", 0.01)

    class EmptyManager:
        async def search_all(self, *args, **kwargs):
            await asyncio.sleep(5)
            return []

    service = search_mod.ImageSearchService()
    service.manager = EmptyManager()
    response = await service.search("tomato", limit=5)
    assert response.results == []
    assert response.total_results == 0
    assert await _no_pending_tasks() == []


@pytest.mark.asyncio
async def test_partial_results_have_no_duplicates():
    ddgs = FakeProvider([_plain("Toy Car", url="https://example.com/1.jpg")])
    facts = FakeProvider([_tomato("https://example.com/2.jpg")])
    slow = FakeProvider([_tomato("https://example.com/3.jpg")], delay=10)
    manager = _manager([
        _config("DDGS Images", ddgs, priority=1),
        _config("Open Food Facts", facts, priority=2),
        _config("Openverse", slow, priority=3),
    ])
    q = process_query("tomato")
    collected = []
    task = asyncio.create_task(
        manager.search_all(
            AsyncMock(spec=httpx.AsyncClient), "tomato", q, limit=5, collected=collected
        )
    )
    for _ in range(200):
        if len(collected) >= 2:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    urls = [item["image_url"] for item in collected]
    assert len(urls) == len(set(urls))


@pytest.mark.asyncio
async def test_cancellation_leaves_no_managed_tasks():
    ddgs = FakeProvider([_tomato("https://example.com/ddgs.jpg")], delay=5)
    manager = _manager([_config("DDGS Images", ddgs, priority=1)])
    q = process_query("tomato")
    task = asyncio.create_task(
        manager.search_all(AsyncMock(spec=httpx.AsyncClient), "tomato", q, limit=5)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _no_pending_tasks() == []


# ------------------------------------------------- Step 4: telemetry privacy

def test_raw_query_is_not_logged(monkeypatch, caplog):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "unit-test-telemetry-secret")
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event("cache", query="aavin milk private", status="hit")
    text = caplog.text
    assert "aavin milk private" not in text
    assert '"query_length": 18' in text
    assert '"query_id"' in text
    assert '"status": "hit"' in text


def test_query_id_requires_a_configured_secret(monkeypatch, caplog):
    monkeypatch.delenv("API_KEY_HASH_SECRET", raising=False)
    monkeypatch.delenv("TELEMETRY_HASH_SECRET", raising=False)
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event("cache", query="tomato", status="miss")
    text = caplog.text
    assert '"query_length": 6' in text
    assert "query_id" not in text


def test_sensitive_fields_are_not_logged(caplog):
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event(
            "provider_result",
            provider="DDGS Images",
            latency_ms=12.5,
            api_key="secret-key",
            authorization="Bearer abc",
            cookie="session=1",
        )
    text = caplog.text
    assert "secret-key" not in text
    assert "Bearer abc" not in text
    assert "session=1" not in text
    assert "api_key" not in text
    assert "DDGS Images" in text
    assert '"latency_ms": 12.5' in text


def test_logging_failure_does_not_raise(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("log backend down")

    monkeypatch.setattr(telemetry_mod.logger, "info", boom)
    telemetry_mod.log_search_event("search_start", query="tomato")


# ---------------------------------------------- Step 5: legacy cache policy

def test_current_cache_records_respect_threshold():
    images = [
        {"image_url": "https://example.com/a.jpg", "product_name": "Tomato", "relevance": 0.69},
        {"image_url": "https://example.com/b.jpg", "product_name": "Tomato", "relevance": 0.70},
        {"image_url": "https://example.com/c.jpg", "product_name": "Tomato", "relevance": 0.72},
    ]
    kept = filter_cached_images(images, limit=5)
    assert [img["relevance"] for img in kept] == [0.70, 0.72]


def test_legacy_record_with_metadata_is_rescored():
    images = [
        {
            "image_url": "https://example.com/t.jpg",
            "product_name": "Tomato",
            "category": "Fruits and Vegetables",
            "source": "DDGS Images",
        }
    ]
    kept = filter_cached_images(images, limit=5, query_info=process_query("tomato"))
    assert len(kept) == 1
    assert kept[0]["relevance"] >= MIN_RELEVANCE_THRESHOLD
    assert "relevance" not in images[0]


def test_legacy_record_without_query_is_a_miss():
    images = [
        {
            "image_url": "https://example.com/t.jpg",
            "product_name": "Tomato",
            "category": "Fruits and Vegetables",
        }
    ]
    assert filter_cached_images(images, limit=5) == []


def test_legacy_record_without_metadata_is_a_miss():
    images = [{"image_url": "https://example.com/x.jpg"}]
    assert filter_cached_images(images, limit=5, query_info=process_query("tomato")) == []


def test_legacy_filter_does_not_touch_the_database(monkeypatch):
    def boom():
        raise AssertionError("cache filtering must not use the database")

    monkeypatch.setattr(mongodb, "get_image_search_collection", boom)
    images = [
        {
            "image_url": "https://example.com/t.jpg",
            "product_name": "Tomato",
            "category": "Fruits and Vegetables",
            "source": "DDGS Images",
        }
    ]
    kept = filter_cached_images(images, limit=5, query_info=process_query("tomato"))
    assert len(kept) == 1
