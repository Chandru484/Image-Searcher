"""Integration tests: cached results re-scored through the API endpoints.

Verifies that both /api/search and /api/search/batch route cached images
through the current ranking logic, that fully-rejected caches fall through
to the live provider-search flow, and that cached ordering is preserved.
"""

import pytest

import app.api.search as search_api
from app.schemas.image_schema import (
    BatchSearchRequest,
    ImageResult,
    SearchResponse,
)


def _cached_img(name, relevance, source="DDGS Images", category="General",
                brand=None, unbranded=True, url="https://example.com/x.jpg"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "image_url": url,
        "source": source,
        "is_unbranded": unbranded,
        "match_type": "exact_product",
        "relevance": relevance,
        "license": "test-license",
        "creator": "test-creator",
    }


DRAGON_ART = (
    "Close Up Dragon Face, Realistic digital art, Rainbow Dragon, 3d Render"
)


def _cached_doc(images, query="dragon fruit"):
    return {
        "query": query,
        "normalized_query": query,
        "original_query": query,
        "category": "Fruits and Vegetables",
        "brand": None,
        "detected_language": "english",
        "unbranded_only": False,
        "images": images,
    }


def _patch_mongo(monkeypatch, doc):
    monkeypatch.setattr(search_api, "is_mongo_connected", lambda: True)
    monkeypatch.setattr(search_api, "find_cached_search", lambda *a, **k: doc)
    monkeypatch.setattr(
        search_api, "save_search_response_to_mongo", lambda *a, **k: True
    )


# ------------------------------------ 1. stale cached art rejected on read

@pytest.mark.asyncio
async def test_search_endpoint_rescores_stale_cached_dragon_art(monkeypatch):
    doc = _cached_doc([
        _cached_img(DRAGON_ART, 0.90, url="https://example.com/art.jpg"),
        _cached_img(
            "Fresh Dragon Fruit", 0.88,
            category="Fruits and Vegetables",
            url="https://example.com/fruit.jpg",
        ),
    ])
    _patch_mongo(monkeypatch, doc)

    response = await search_api.search_product_images(
        q="dragon fruit", limit=5, category="all",
        unbranded=False, source=None, _rl=None,
    )
    names = [r.product_name for r in response.results]
    assert DRAGON_ART not in names
    assert "Fresh Dragon Fruit" in names
    assert all(r.relevance >= 0.70 for r in response.results)


# ----------------------- 2. fully rejected cache falls through to live search

@pytest.mark.asyncio
async def test_fully_rejected_cache_falls_through_to_live_search(monkeypatch):
    doc = _cached_doc([
        _cached_img(DRAGON_ART, 0.90, url="https://example.com/art.jpg"),
    ])
    _patch_mongo(monkeypatch, doc)

    live_called = []

    async def fake_search(**kwargs):
        live_called.append(kwargs.get("query"))
        return SearchResponse(
            query="dragon fruit",
            category="Fruits and Vegetables",
            total_results=1,
            results=[
                ImageResult(
                    product_name="Dragon Fruit",
                    category="Fruits and Vegetables",
                    image_url="https://example.com/live.jpg",
                    source="DDGS Images",
                    match_type="exact_product",
                    relevance=0.99,
                )
            ],
        )

    monkeypatch.setattr(search_api.search_service, "search", fake_search)

    response = await search_api.search_product_images(
        q="dragon fruit", limit=5, category="all",
        unbranded=False, source=None, _rl=None,
    )
    assert live_called == ["dragon fruit"]
    assert [r.image_url for r in response.results] == [
        "https://example.com/live.jpg"
    ]


# --------------------------------- 3. batch endpoint uses the same re-scoring

@pytest.mark.asyncio
async def test_batch_endpoint_rescores_cached_images(monkeypatch):
    doc = _cached_doc([
        _cached_img(DRAGON_ART, 0.90, url="https://example.com/art.jpg"),
        _cached_img(
            "Fresh Dragon Fruit", 0.88,
            category="Fruits and Vegetables",
            url="https://example.com/fruit.jpg",
        ),
    ])
    _patch_mongo(monkeypatch, doc)

    payload = BatchSearchRequest(queries=["dragon fruit"], limit_per_query=5)
    response = await search_api.search_batch_products(payload, _rl=None)
    names = [r.product_name for r in response.results[0].results]
    assert DRAGON_ART not in names
    assert "Fresh Dragon Fruit" in names


# -------------------- 4. cached results follow the quality-first policy

@pytest.mark.asyncio
async def test_cached_mixed_sources_trim_to_ddgs(monkeypatch):
    """A stale cache doc mixing DDGS and fallback providers returns DDGS only."""
    doc = _cached_doc([
        _cached_img(
            "Aavin Milk", 0.99, source="DDGS Images",
            category="General", brand=None, unbranded=True,
            url="https://example.com/ddgs.jpg",
        ),
        _cached_img(
            "Aavin Milk", 1.0, source="Open Food Facts",
            category="Packaged Groceries", brand="Aavin", unbranded=False,
            url="https://example.com/off.jpg",
        ),
    ], query="Aavin Milk")
    doc["category"] = "Packaged Groceries"
    _patch_mongo(monkeypatch, doc)

    response = await search_api.search_product_images(
        q="Aavin Milk", limit=5, category="all",
        unbranded=False, source=None, _rl=None,
    )
    sources = [r.source for r in response.results]
    assert sources == ["DDGS Images"]


@pytest.mark.asyncio
async def test_cached_facts_only_doc_keeps_all_results(monkeypatch):
    """When DDGS produced nothing acceptable, cached fallback results stay."""
    doc = _cached_doc([
        _cached_img(
            "Aavin Milk", 1.0, source="Open Food Facts",
            category="Packaged Groceries", brand="Aavin", unbranded=False,
            url="https://example.com/off1.jpg",
        ),
        _cached_img(
            "Aavin Milk", 0.9, source="Open Beauty Facts",
            category="Packaged Groceries", brand="Aavin", unbranded=False,
            url="https://example.com/obf.jpg",
        ),
    ], query="Aavin Milk")
    doc["category"] = "Packaged Groceries"
    # Stage 3.71: a fact-only doc is only served when the provider mix was
    # checked recently — this simulates the steady state after a refresh
    # confirmed DDGS genuinely has nothing acceptable for the query.
    from datetime import datetime, timezone
    doc["provider_mix_checked_at"] = datetime.now(timezone.utc)
    _patch_mongo(monkeypatch, doc)

    response = await search_api.search_product_images(
        q="Aavin Milk", limit=5, category="all",
        unbranded=False, source=None, _rl=None,
    )
    assert len(response.results) == 2
