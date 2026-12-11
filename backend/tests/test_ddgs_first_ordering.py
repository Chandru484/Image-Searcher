"""DDGS-first result ordering.

Accepted DDGS Images results must lead the final list; other providers fill
the remaining slots up to the existing maximum of five. Provider execution
order (DDGS -> fact providers -> Openverse -> Tavily) is unchanged.
"""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

import app.services.image_search as search_mod
import app.services.image_search_manager as mgr_mod
from app.services.image_ranker import rank_and_filter_results
from app.services.image_search import ImageSearchService
from app.services.image_search_manager import ImageSearchManager, ProviderConfig
from app.services.query_processor import process_query


def _item(name, source, url, brand=None, category="General", unbranded=True):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": url,
        "is_unbranded": unbranded,
    }


def _ddgs(name, url, **kw):
    return _item(name, "DDGS Images", url, **kw)


def _facts(name, url, brand=None, **kw):
    return _item(name, "Open Food Facts", url, brand=brand, **kw)


# ------------------------------------------------- 1. DDGS accepted first

def test_accepted_ddgs_images_come_before_other_providers():
    """A lower-relevance accepted DDGS image still outranks other providers."""
    q = process_query("Aavin Milk")
    items = [
        # relevance 1.0 exact_product from a fact provider
        _facts(
            "Aavin Milk", "https://example.com/off.jpg",
            brand="Aavin", category="Packaged Groceries", unbranded=False,
        ),
        # accepted DDGS image (branded query requires brand evidence, so a
        # bare "Milk" title no longer qualifies - Stage 3.62B contract)
        _ddgs("Aavin Milk 500ml", "https://example.com/ddgs.jpg"),
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert [r.source for r in ranked] == ["DDGS Images", "Open Food Facts"]
    assert ranked[0].image_url == "https://example.com/ddgs.jpg"


def test_ddgs_group_keeps_relevance_order_within_itself():
    # Branded queries no longer accept brandless titles (Stage 3.62B), so a
    # generic two-token query exercises the same intra-DDGS ordering.
    q = process_query("Cow Milk")
    items = [
        _ddgs("Dairy Milk", "https://example.com/ddgs_low.jpg", category=q.category),
        _ddgs("Cow Milk", "https://example.com/ddgs_high.jpg", category=q.category),
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert [r.image_url for r in ranked] == [
        "https://example.com/ddgs_high.jpg",
        "https://example.com/ddgs_low.jpg",
    ]


# --------------------------------------- 2. Other providers fill the slots

@pytest.mark.asyncio
async def test_other_providers_fill_remaining_slots(monkeypatch):
    raw = [
        _ddgs("Aavin Milk", f"https://example.com/ddgs{i}.jpg") for i in range(2)
    ] + [
        _facts(
            f"Aavin Milk variant {i}", f"https://example.com/off{i}.jpg",
            brand="Aavin", category="Packaged Groceries", unbranded=False,
        )
        for i in range(4)
    ]

    async def fake_search_all(self, **kwargs):
        return list(raw)

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)

    response = await ImageSearchService().search("Aavin Milk", limit=5)
    sources = [r.source for r in response.results]
    assert sources[:2] == ["DDGS Images", "DDGS Images"]
    assert sources[2:] == ["Open Food Facts"] * 3
    assert response.total_results == 5


# ------------------------------------------ 3. DDGS below threshold excluded

def test_ddgs_below_relevance_threshold_is_excluded():
    q = process_query("tomato")
    items = [
        # 0.35 for a plain tomato query - must never be displayed
        _ddgs(
            "Tomato Ketchup", "https://example.com/ketchup.jpg",
            category="Beverages and Snacks",
        ),
        _facts(
            "Fresh Tomatoes", "https://example.com/fresh.jpg",
            category="Fruits and Vegetables",
        ),
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert all(r.source != "DDGS Images" for r in ranked)
    assert [r.image_url for r in ranked] == ["https://example.com/fresh.jpg"]


# ------------------------------------------------------- 4. Deduplication

@pytest.mark.asyncio
async def test_duplicate_images_are_removed(monkeypatch):
    shared = "https://example.com/same.jpg"
    raw = [
        _ddgs("Tomato", shared + "?utm_source=ddgs"),
        _facts(
            "Tomato", shared + "?gclid=123",
            category="Fruits and Vegetables",
        ),
        _ddgs("Tomato", "https://example.com/other.jpg"),
    ]

    async def fake_search_all(self, **kwargs):
        return list(raw)

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)

    response = await ImageSearchService().search("tomato", limit=5)
    urls = [r.image_url for r in response.results]
    assert len(urls) == len(set(urls)) == 2
    assert any(u.startswith(shared) for u in urls)


# ---------------------------------------------------- 5. Maximum is five

@pytest.mark.asyncio
async def test_result_count_never_exceeds_five(monkeypatch):
    raw = [
        _ddgs("Tomato", f"https://example.com/ddgs{i}.jpg") for i in range(7)
    ] + [
        _facts(
            "Tomato", f"https://example.com/off{i}.jpg",
            category="Fruits and Vegetables",
        )
        for i in range(3)
    ]

    async def fake_search_all(self, **kwargs):
        return list(raw)

    async def fake_score(client, url, timeout=6.0):
        return 0.9

    monkeypatch.setattr(ImageSearchManager, "search_all", fake_search_all)
    monkeypatch.setattr(search_mod, "score_image_quality", fake_score)

    response = await ImageSearchService().search("tomato", limit=5)
    assert response.total_results == 5
    assert len(response.results) == 5
    assert all(r.source == "DDGS Images" for r in response.results)


def test_ranker_limit_still_caps_results():
    q = process_query("tomato")
    items = [
        _ddgs("Tomato", f"https://example.com/ddgs{i}.jpg") for i in range(8)
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert len(ranked) == 5


# --------------------------------- 6. Provider execution order unchanged

def test_provider_selection_order_is_unchanged():
    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager._init_providers()
    manager.ai_manager = None
    q = process_query("Tata Salt")
    names = [c.name for c in manager.get_providers_for_category(q)]
    assert names == [
        "DDGS Images",
        "Open Food Facts",
        "Openverse",
        "Tavily Images",
    ]


class _FakeProvider:
    def __init__(self, tag, order, images=None):
        self.tag = tag
        self.order = order
        self.images = images or []
        self.is_configured = True
        self.calls = 0

    async def search(self, client, query, query_info, limit=5):
        self.calls += 1
        self.order.append(self.tag)
        return list(self.images)


@pytest.mark.asyncio
async def test_search_all_executes_providers_in_fixed_order(monkeypatch):
    order = []

    ddgs = _FakeProvider("DDGS Images", order)
    facts = _FakeProvider("Open Food Facts", order)
    openverse = _FakeProvider("Openverse", order)
    tavily = _FakeProvider("Tavily Images", order)

    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager.providers = [
        ProviderConfig(name="DDGS Images", provider=ddgs, priority=1),
        ProviderConfig(name="Open Food Facts", provider=facts, priority=2),
        ProviderConfig(name="Openverse", provider=openverse, priority=5),
        ProviderConfig(name="Tavily Images", provider=tavily, priority=6),
    ]
    manager.ai_manager = None

    monkeypatch.setattr(mgr_mod, "TAVILY_ENABLED", True)
    monkeypatch.setattr(
        ImageSearchManager, "_relevant_count", lambda self, a, qi: 0
    )

    q = process_query("tomato")
    await manager.search_all(
        AsyncMock(spec=httpx.AsyncClient), "tomato", q, limit=5
    )

    assert order == [
        "DDGS Images",
        "Open Food Facts",
        "Openverse",
        "Tavily Images",
    ]
    assert ddgs.calls == facts.calls == openverse.calls == tavily.calls == 1
