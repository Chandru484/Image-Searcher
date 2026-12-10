import pytest

from app.providers.tavily import TavilyImageProvider
from app.services.query_processor import process_query
from backend.tests.async_test_utils import run_sync


def test_tavily_provider_standby_when_key_missing(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY_FALLBACK", raising=False)

    provider = TavilyImageProvider()
    assert provider.is_configured is False

    query_info = process_query("Apple")
    results = run_sync(provider.search(None, "Apple", query_info, limit=5))
    assert results == []


def test_tavily_provider_parses_string_and_dict_images(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    monkeypatch.delenv("TAVILY_API_KEY_FALLBACK", raising=False)

    provider = TavilyImageProvider()
    assert provider.is_configured is True

    response = {
        "results": [
            {
                "title": "Fresh Red Apple Fruit on White Background",
                "url": "https://example.com/article/apple",
                "favicon": "https://example.com/favicon.ico",
            }
        ],
        "images": [
            "https://example.com/apple.jpg",
            {"url": "https://example.com/apple2.jpg"},
        ],
    }

    monkeypatch.setattr(
        provider, "_search_sync", lambda key, query, limit: response
    )

    query_info = process_query("Apple", unbranded=True)
    results = run_sync(provider.search(None, "Apple", query_info, limit=5))

    assert len(results) == 2
    assert results[0]["image_url"] == "https://example.com/apple.jpg"
    assert results[1]["image_url"] == "https://example.com/apple2.jpg"
    assert results[0]["product_name"] == "Fresh Red Apple Fruit on White Background"
    assert results[0]["source_url"] == "https://example.com/article/apple"
    assert "Tavily Images" in results[0]["source"]
    assert results[0]["is_unbranded"] is True


def test_tavily_provider_uses_fallback_key(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-primary")
    monkeypatch.setenv("TAVILY_API_KEY_FALLBACK", "tvly-fallback")

    provider = TavilyImageProvider()
    calls = []

    def fake_search(api_key, query, limit):
        calls.append(api_key)
        if api_key == "tvly-primary":
            raise RuntimeError("401 invalid key")
        return {"results": [], "images": ["https://example.com/fallback.jpg"]}

    monkeypatch.setattr(provider, "_search_sync", fake_search)

    query_info = process_query("Salt")
    results = run_sync(provider.search(None, "Salt", query_info, limit=5))

    assert calls == ["tvly-primary", "tvly-fallback"]
    assert len(results) == 1
    assert results[0]["image_url"] == "https://example.com/fallback.jpg"


def test_tavily_provider_handles_empty_images(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")

    provider = TavilyImageProvider()
    monkeypatch.setattr(
        provider, "_search_sync", lambda key, query, limit: {"results": [], "images": []}
    )

    query_info = process_query("Salt")
    results = run_sync(provider.search(None, "Salt", query_info, limit=5))
    assert results == []


def test_tavily_provider_handles_exception(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")

    provider = TavilyImageProvider()

    def boom(key, query, limit):
        raise RuntimeError("429 rate limit")

    monkeypatch.setattr(provider, "_search_sync", boom)

    query_info = process_query("Salt")
    results = run_sync(provider.search(None, "Salt", query_info, limit=5))
    assert results == []


def test_tavily_results_ranked_with_highest_priority():
    from app.services.image_ranker import rank_and_filter_results

    query_info = process_query("milkbikis biscuit")

    tavily_item = {
        "product_name": "Britannia Milk Bikis Biscuits Pack",
        "brand": "Britannia",
        "category": "Beverages and Snacks",
        "image_url": "https://example.com/tavily.jpg",
        "source": "Tavily Images (bigbasket.com)",
        "is_unbranded": False,
    }

    other_item = {
        "product_name": "Britannia Milk Bikis Biscuits",
        "brand": "Britannia",
        "category": "Beverages and Snacks",
        "image_url": "https://example.com/other.jpg",
        "source": "Open Food Facts",
        "is_unbranded": False,
    }

    ranked = rank_and_filter_results([tavily_item, other_item], query_info, limit=5)
    assert len(ranked) == 2
    assert ranked[0].source.startswith("Tavily Images")
    assert ranked[0].product_name == "Britannia Milk Bikis Biscuits Pack"
