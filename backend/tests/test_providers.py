import httpx
from app.providers.openfoodfacts import OpenFoodFactsProvider
from app.providers.wikimedia import WikimediaCommonsProvider
from app.providers.openbeautyfacts import OpenBeautyFactsProvider
from app.providers.openproductsfacts import OpenProductsFactsProvider
from app.providers.openverse import OpenverseProvider
from app.services.query_processor import process_query
from backend.tests.async_test_utils import run_sync

from backend.tests.fixtures.sample_responses import (
    OPEN_FOOD_FACTS_TATA_SALT,
    WIKIMEDIA_COMMONS_APPLE,
    OPEN_BEAUTY_FACTS_DOVE,
    OPEN_PRODUCTS_FACTS_SURF_EXCEL,
    OPENVERSE_APPLE,
)


class MockHttpClient:
    def __init__(self, fixture_data=None, raise_exc=None):
        self.fixture_data = fixture_data
        self.raise_exc = raise_exc

    async def get(self, *args, **kwargs):
        if self.raise_exc:
            raise self.raise_exc
        return httpx.Response(200, json=self.fixture_data)


def test_openfoodfacts_parser():
    provider = OpenFoodFactsProvider()
    query_info = process_query("Tata Salt")
    client = MockHttpClient(fixture_data=OPEN_FOOD_FACTS_TATA_SALT)

    results = run_sync(provider.search(client, "Tata Salt", query_info, limit=5))
    assert len(results) == 1
    item = results[0]
    assert "Tata Salt" in item["product_name"]
    assert item["brand"] == "Tata"
    assert "openfoodfacts.org" in item["image_url"]
    assert item["source"] == "Open Food Facts"


def test_wikimedia_parser():
    provider = WikimediaCommonsProvider()
    query_info = process_query("Apple")
    client = MockHttpClient(fixture_data=WIKIMEDIA_COMMONS_APPLE)

    results = run_sync(provider.search(client, "Apple", query_info, limit=5))
    assert len(results) == 1
    item = results[0]
    assert "Apple" in item["product_name"]
    assert "wikimedia.org" in item["image_url"]
    assert item["source"] == "Wikimedia Commons"
    assert "CC BY-SA 4.0" in item["license"]


def test_openbeautyfacts_parser():
    provider = OpenBeautyFactsProvider()
    query_info = process_query("Dove Soap")
    client = MockHttpClient(fixture_data=OPEN_BEAUTY_FACTS_DOVE)

    results = run_sync(provider.search(client, "Dove Soap", query_info, limit=5))
    assert len(results) == 1
    item = results[0]
    assert "Dove" in item["product_name"]
    assert item["brand"] == "Dove"
    assert item["category"] == "Personal Care"


def test_openproductsfacts_parser():
    provider = OpenProductsFactsProvider()
    query_info = process_query("Surf Excel")
    client = MockHttpClient(fixture_data=OPEN_PRODUCTS_FACTS_SURF_EXCEL)

    results = run_sync(provider.search(client, "Surf Excel", query_info, limit=5))
    assert len(results) == 1
    item = results[0]
    assert "Surf Excel" in item["product_name"]
    assert item["category"] == "Household Products"


def test_provider_error_handling_does_not_crash():
    provider = OpenFoodFactsProvider()
    query_info = process_query("Tata Salt")
    client = MockHttpClient(raise_exc=httpx.ConnectError("Network unreachable"))

    results = run_sync(provider.search(client, "Tata Salt", query_info, limit=5))
    assert results == []


def test_openverse_parser():
    provider = OpenverseProvider()
    query_info = process_query("Apple")
    client = MockHttpClient(fixture_data=OPENVERSE_APPLE)

    results = run_sync(provider.search(client, "Apple", query_info, limit=5))
    assert len(results) == 2
    item = results[0]
    assert "Apple" in item["product_name"]
    assert "staticflickr.com" in item["image_url"]
    assert item["source"] == "Openverse"
    assert "Creative Commons" in item["license"]
    assert item["is_unbranded"] is True
