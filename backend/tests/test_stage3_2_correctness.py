import asyncio
import logging

import pytest

import app.api.search as search_api
import app.database.mongodb as mongodb
import app.services.image_ranker as ranker
from app.schemas.image_schema import ImageResult
from app.services.image_ranker import calculate_relevance, rank_and_filter_results
from app.services.image_validator import normalize_image_url
from app.services.query_processor import (
    build_provider_query,
    dedupe_terms,
    process_query,
)
from app.services.telemetry import log_search_event
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def _item(name, brand=None, source="DDGS Images", is_unbranded=True, category="Fruits and Vegetables", url="https://example.com/x.jpg"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": url,
        "is_unbranded": is_unbranded,
    }


# ---------------------------------------------------------------- D1 threshold

def test_threshold_is_070_and_ranker_drops_below(monkeypatch):
    assert MIN_RELEVANCE_THRESHOLD == 0.70
    q = process_query("tomato")
    scores = {"below": 0.69, "at": 0.70, "above": 0.71}

    def fake_relevance(item, query_info):
        return scores[item.get("product_name", "below")], "generic_keyword"

    monkeypatch.setattr(ranker, "calculate_relevance", fake_relevance)
    items = [
        {"product_name": "below", "image_url": "https://example.com/1.jpg"},
        {"product_name": "at", "image_url": "https://example.com/2.jpg"},
        {"product_name": "above", "image_url": "https://example.com/3.jpg"},
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert [r.relevance for r in ranked] == [0.71, 0.70]


def test_score_below_threshold_rejected():
    q = process_query("tomato")
    rel, _ = calculate_relevance(_item("Unrelated filler product"), q)
    assert rel < MIN_RELEVANCE_THRESHOLD


def test_cached_results_use_same_contract():
    images = [
        {"image_url": "https://example.com/a.jpg", "relevance": 0.50},
        {"image_url": "https://example.com/b.jpg", "relevance": 0.70},
        {"image_url": "https://example.com/c.jpg", "relevance": 0.95},
    ]
    kept = mongodb.filter_cached_images(images, limit=5)
    assert [img["relevance"] for img in kept] == [0.70, 0.95]


# ------------------------------------------------------- D2 competing brands

def test_branded_query_accepts_matching_brand():
    q = process_query("Aavin Milk")
    rel, match_type = calculate_relevance(
        _item("Aavin Milk", brand="Aavin", source="Open Food Facts", is_unbranded=False, category="Packaged Groceries"),
        q,
    )
    assert match_type in ("exact_product", "same_brand")
    assert is_relevant_score(rel)


def test_branded_query_rejects_explicit_competing_brand():
    q = process_query("Aavin Milk")
    rel, match_type = calculate_relevance(
        _item("Parle Milk", brand="Parle", source="Open Food Facts", is_unbranded=False, category="Beverages and Snacks"),
        q,
    )
    assert match_type == "generic_keyword"
    assert not is_relevant_score(rel)


def test_branded_query_rejects_competing_brand_in_title_without_metadata():
    # DDGS and Openverse set brand=None. The title still names another brand.
    q = process_query("Aavin Milk")
    rel, match_type = calculate_relevance(
        _item("Parle Milk", brand=None, source="DDGS Images", is_unbranded=True, category="General"),
        q,
    )
    assert match_type == "generic_keyword"
    assert not is_relevant_score(rel)


def test_branded_query_rejects_unknown_brand_without_brand_evidence():
    # Stage 3.62B: product-word overlap alone is not brand evidence; a
    # brandless title must not substitute for the requested brand.
    q = process_query("Aavin Milk")
    rel, _ = calculate_relevance(
        _item("Milk 500ml", brand=None, source="Open Food Facts", is_unbranded=False, category="Packaged Groceries"),
        q,
    )
    assert not is_relevant_score(rel)


# ---------------------------------------------------- D3 negative keywords

@pytest.mark.parametrize(
    "query, matching, rejected",
    [
        ("tomato", "Fresh Tomatoes", "Tomato Ketchup"),
        ("tomato", "Fresh Tomatoes", "Tomato Sauce"),
        ("onion", "Fresh Onion", "Onion Powder"),
        ("potato", "Fresh Potato", "Potato Chips"),
        ("fresh turmeric", "Fresh Turmeric Root", "Turmeric Powder"),
    ],
)
def test_plain_query_rejects_other_product_form(query, matching, rejected):
    q = process_query(query)
    good_rel, _ = calculate_relevance(_item(matching), q)
    bad_rel, bad_type = calculate_relevance(_item(rejected), q)
    assert is_relevant_score(good_rel), (query, matching, good_rel)
    assert not is_relevant_score(bad_rel), (query, rejected, bad_rel)
    assert bad_type == "generic_keyword"


def test_explicit_product_form_is_allowed():
    q = process_query("tomato ketchup")
    rel, match_type = calculate_relevance(_item("Tomato Ketchup", category="Beverages and Snacks"), q)
    assert match_type == "exact_product"
    assert is_relevant_score(rel)


def test_turmeric_powder_query_is_allowed():
    q = process_query("turmeric powder")
    rel, _ = calculate_relevance(_item("Turmeric Powder", category="Packaged Groceries"), q)
    assert is_relevant_score(rel)


def test_milk_query_rejects_milk_powder():
    q = process_query("milk")
    rel, _ = calculate_relevance(_item("Milk Powder"), q)
    assert not is_relevant_score(rel)


# --------------------------------------------------------------- D4 brand dup

def test_provider_query_does_not_repeat_brand():
    q = process_query("Tata Salt")
    text = build_provider_query("Tata Salt", q, "official product image white background")
    assert text.lower().count("tata") == 1
    assert text.lower().startswith("tata salt")


def test_open_food_facts_terms_do_not_repeat_brand():
    from app.providers.openfoodfacts import OpenFoodFactsProvider

    q = process_query("Tata Salt")
    terms = OpenFoodFactsProvider()._build_search_terms("Tata Salt", q)
    assert terms
    assert all(term.lower().count("tata") == 1 for term in terms)


def test_aavin_terms_do_not_repeat_brand():
    from app.providers.openfoodfacts import OpenFoodFactsProvider

    q = process_query("Aavin paal")
    terms = OpenFoodFactsProvider()._build_search_terms("aavin milk", q)
    assert all(term.lower().count("aavin") == 1 for term in terms)


def test_dedupe_terms_is_bounded_and_unique():
    terms = dedupe_terms(["a", "A", " b ", "b", "c", "d", "e", "f"], cap=4)
    assert terms == ["a", "b", "c", "d"]


# ---------------------------------------------------------- D5 cache behaviour

class _FakeCollection:
    def __init__(self, doc=None):
        self.doc = doc
        self.filter = None

    def find_one(self, filter_query):
        self.filter = filter_query
        return self.doc


def test_cache_lookup_filters_by_category(monkeypatch):
    fake = _FakeCollection()
    monkeypatch.setattr(mongodb, "get_image_search_collection", lambda: fake)
    mongodb.find_cached_search("tomato", "tomato", category="Beverages and Snacks")
    assert {"category": "Beverages and Snacks"} in fake.filter["$and"]


def test_cache_lookup_without_category_has_no_category_filter(monkeypatch):
    fake = _FakeCollection()
    monkeypatch.setattr(mongodb, "get_image_search_collection", lambda: fake)
    mongodb.find_cached_search("tomato", "tomato")
    assert not any("category" in clause for clause in fake.filter["$and"])


def test_cache_limit_never_exceeds_requested_limit():
    images = [
        {"image_url": f"https://example.com/{i}.jpg", "relevance": 0.9}
        for i in range(5)
    ]
    assert len(mongodb.filter_cached_images(images, limit=1)) == 1
    assert len(mongodb.filter_cached_images(images, limit=3)) == 3


# ------------------------------------------------------- D7 cache hit no fetch

@pytest.mark.asyncio
async def test_cache_hit_does_not_download_images(monkeypatch):
    async def boom(*args, **kwargs):
        raise AssertionError("cache hit must not download images")

    monkeypatch.setattr(search_api, "score_image_quality", boom)
    images = [
        ImageResult(
            product_name="Tomato",
            category="Fruits and Vegetables",
            image_url="https://example.com/t.jpg",
            source="DDGS Images",
            match_type="exact_product",
            relevance=0.96,
        )
    ]
    result = await search_api._drop_dead_images(images, max_checks=0)
    assert result == images


def test_cache_check_limit_defaults_to_zero(monkeypatch):
    monkeypatch.delenv("CACHE_IMAGE_CHECK_LIMIT", raising=False)
    assert search_api._cache_check_limit() == 0


@pytest.mark.asyncio
async def test_bounded_cache_check_keeps_unchecked_images(monkeypatch):
    calls = []

    async def fake_score(client, url, timeout=6.0):
        calls.append(url)
        return 0.0

    monkeypatch.setattr(search_api, "score_image_quality", fake_score)
    images = [
        ImageResult(product_name="A", category="Other", image_url="https://example.com/a.jpg", source="DDGS Images", match_type="generic_keyword", relevance=0.9),
        ImageResult(product_name="B", category="Other", image_url="https://example.com/b.jpg", source="DDGS Images", match_type="generic_keyword", relevance=0.9),
    ]
    result = await search_api._drop_dead_images(images, max_checks=1)
    assert calls == ["https://example.com/a.jpg"]
    assert [img.product_name for img in result] == ["B"]


# ------------------------------------------------------------- D6 URL dedupe

def test_tracking_parameters_are_stripped():
    a = normalize_image_url("https://example.com/a.jpg?utm_source=x&fbclid=1")
    b = normalize_image_url("https://example.com/a.jpg?gclid=2")
    assert a == b == "https://example.com/a.jpg"


def test_meaningful_parameters_are_kept():
    url = normalize_image_url("https://example.com/a.jpg?id=42&utm_source=x")
    assert url == "https://example.com/a.jpg?id=42"


# -------------------------------------------------------------- D9 telemetry

def test_telemetry_event_is_structured_and_drops_secrets(caplog):
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        log_search_event(
            "provider_result",
            provider="DDGS Images",
            success=True,
            latency_ms=12.5,
            api_key="should-not-appear",
        )
    text = caplog.text
    assert "search_telemetry" in text
    assert "provider_result" in text
    assert "DDGS Images" in text
    assert "should-not-appear" not in text
    assert "api_key" not in text
