import pytest
import httpx
from app.providers.google import GoogleImageProvider
from app.services.query_processor import process_query
from backend.tests.async_test_utils import run_sync


class MockGoogleClient:
    def __init__(self, status_code=200, json_data=None):
        self.status_code = status_code
        self.json_data = json_data or {}

    async def get(self, *args, **kwargs):
        return httpx.Response(self.status_code, json=self.json_data)


def test_google_provider_standby_when_keys_missing(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_SEARCH_ENGINE_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CSE_ID", raising=False)

    provider = GoogleImageProvider()
    assert provider.is_configured is False

    query_info = process_query("Apple")
    client = MockGoogleClient()
    results = run_sync(provider.search(client, "Apple", query_info, limit=5))
    assert results == []


def test_google_provider_parses_valid_response(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GOOGLE_SEARCH_ENGINE_ID", "test-cx-123")

    provider = GoogleImageProvider()
    assert provider.is_configured is True

    mock_items = {
        "items": [
            {
                "title": "Fresh Red Apple Fruit on White Background",
                "link": "https://example.com/apple.jpg",
                "displayLink": "example.com",
                "image": {
                    "thumbnailLink": "https://example.com/apple_thumb.jpg",
                    "contextLink": "https://example.com/article/apple",
                },
            }
        ]
    }

    client = MockGoogleClient(status_code=200, json_data=mock_items)
    query_info = process_query("Apple", unbranded=True)
    results = run_sync(provider.search(client, "Apple", query_info, limit=5))

    assert len(results) == 1
    item = results[0]
    assert item["product_name"] == "Fresh Red Apple Fruit on White Background"
    assert item["image_url"] == "https://example.com/apple.jpg"
    assert item["thumbnail_url"] == "https://example.com/apple_thumb.jpg"
    assert "Google Images" in item["source"]
    assert item["is_unbranded"] is True


def test_google_provider_handles_quota_exceeded_gracefully(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setenv("GOOGLE_SEARCH_ENGINE_ID", "test-cx")

    provider = GoogleImageProvider()

    error_response = {
        "error": {
            "code": 403,
            "message": "Daily Limit Exceeded",
        }
    }

    client = MockGoogleClient(status_code=403, json_data=error_response)
    query_info = process_query("Salt")
    results = run_sync(provider.search(client, "Salt", query_info, limit=5))

    # Must return empty list without crashing or raising an unhandled exception
    assert results == []


def test_google_results_ranked_with_highest_priority():
    from app.services.image_ranker import rank_and_filter_results

    query_info = process_query("milkbikis biscuit")

    google_item = {
        "product_name": "Britannia Milk Bikis Biscuits Pack",
        "brand": "Britannia",
        "category": "Beverages and Snacks",
        "image_url": "https://example.com/google.jpg",
        "source": "Google Images (bigbasket.com)",
        "is_unbranded": False,
    }

    other_item = {
        "product_name": "Britannia Milk Bikis",
        "brand": "Britannia",
        "category": "Beverages and Snacks",
        "image_url": "https://example.com/other.jpg",
        "source": "Open Food Facts",
        "is_unbranded": False,
    }

    # Even if other_item is passed first, Google Image result must be ranked at the top (#1)
    ranked = rank_and_filter_results([other_item, google_item], query_info, limit=5)
    assert len(ranked) == 2
    assert ranked[0].source.startswith("Google Images")
    assert ranked[0].product_name == "Britannia Milk Bikis Biscuits Pack"
