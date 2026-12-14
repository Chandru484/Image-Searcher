"""Stage 3.69 — 3 Roses brand-phrase matching, numeric-brand safety, and telemetry."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.providers import ddgs as ddgs_mod
from app.providers.ddgs import DDGSImageProvider
from app.services import image_search as search_mod
from app.services import image_search_manager as mgr_mod
from app.services.image_ranker import (
    MIN_RELEVANCE_THRESHOLD,
    brand_evidence_brand,
    calculate_relevance,
    diagnose_candidates,
    rank_and_filter_results,
)
from app.services.query_processor import process_query


def _item(title: str, brand=None, source="DDGS Images", url="https://img.example.com/a.jpg"):
    return {
        "product_name": title,
        "brand": brand,
        "category": "General",
        "image_url": url,
        "thumbnail_url": url,
        "source": source,
        "source_url": "https://retailer.example.com/product",
    }


def test_relevance_threshold_preserved():
    assert MIN_RELEVANCE_THRESHOLD == 0.70


@pytest.mark.parametrize(
    "raw_query",
    ["3 roses 100g", "3Roses 100g", "3-Roses 100g", "Three Roses 100g"],
)
def test_three_roses_query_normalization(raw_query):
    qi = process_query(raw_query)
    assert qi.brand == "3 Roses"
    assert qi.identity_phrase is None
    assert qi.product_terms == ["100g"]


@pytest.mark.parametrize(
    "title",
    [
        "3 Roses Tea 100g",
        "3Roses Tea - 100gm - Vshop",
        "Brooke Bond 3-Roses Natural Care 100g",
        "Brooke Bond 3Roses Dust Tea 100g",
    ],
)
def test_genuine_three_roses_variants_accepted_without_brand_field(title):
    qi = process_query("3 roses 100g")
    item = _item(title, brand=None)
    score, match_type = calculate_relevance(item, qi)
    assert score >= 0.70
    assert match_type == "same_brand"  # size alone never claims exact_product
    assert brand_evidence_brand(item, qi) == "3 Roses"


@pytest.mark.parametrize(
    "title",
    [
        # "three roses" is also an ordinary floral phrase, so the spelled-out
        # form is not affirmative brand evidence (see KNOWN_BRANDS note).
        "Three Roses Tea 100g",
        "Brooke Bond Three Roses Dust Tea 100g",
        "Three Roses Bouquet",
        "Three roses flower arrangement",
    ],
)
def test_spelled_out_three_roses_is_not_brand_evidence(title):
    qi = process_query("3 roses 100g")
    score, _ = calculate_relevance(_item(title), qi)
    assert score < 0.70


def test_three_roses_tea_exact_product_and_variants():
    qi = process_query("3 roses tea")
    score, match_type = calculate_relevance(_item("3Roses Natural Care Tea 250g"), qi)
    assert score >= 0.95
    assert match_type == "exact_product"

    score2, match_type2 = calculate_relevance(_item("Brooke Bond 3-Roses Tea 500g"), qi)
    assert score2 >= 0.95
    assert match_type2 == "exact_product"


def test_three_roses_package_size_conflict_rejected():
    qi_100 = process_query("3 roses 100g")
    score, match_type = calculate_relevance(_item("3 Roses Natural Care 250g"), qi_100)
    assert score < 0.70
    assert match_type == "generic_keyword"

    qi_250 = process_query("3 roses 250g")
    score2, _ = calculate_relevance(_item("3 Roses Tea 100g"), qi_250)
    assert score2 < 0.70

    score3, match_type3 = calculate_relevance(_item("3-Roses Tea 250g"), qi_250)
    assert score3 >= 0.70
    assert match_type3 == "same_brand"


@pytest.mark.parametrize(
    "title",
    [
        "Number 3 graphic red",
        "Number-three clipart icon",
        "3 red balloon clipart",
        "3",
        "Big number 3 vector illustration",
        "3 roses clipart",
        "Three roses vector illustration",
        "Red Label Tea 100g",
    ],
)
def test_unrelated_number_three_and_clipart_rejected(title):
    qi = process_query("3 roses 100g")
    score, _ = calculate_relevance(_item(title), qi)
    assert score < 0.70


def test_other_numeric_brands_and_existing_queries():
    qi_5050 = process_query("Britannia 50-50")
    assert qi_5050.brand == "Britannia"
    ok_score, ok_mt = calculate_relevance(_item("Britannia 50-50 Sweet & Salty Biscuits"), qi_5050)
    assert ok_score >= 0.95 and ok_mt == "exact_product"
    bad_score, _ = calculate_relevance(_item("Number 50 clipart icon"), qi_5050)
    assert bad_score < 0.70

    qi_parle = process_query("Parle-G 100g")
    assert qi_parle.brand == "Parle"
    p_score, _ = calculate_relevance(_item("Parle-G Glucose Biscuits 100g"), qi_parle)
    assert p_score >= 0.95

    qi_bovonto = process_query("Kalimark Bovonto 600ml")
    b_score, _ = calculate_relevance(_item("Kalimark Bovonto 600ml Bottle"), qi_bovonto)
    assert b_score >= 0.70


def test_ddgs_preserves_brand_past_60_chars(monkeypatch):
    long_title = "Buy Brooke Bond Original Assam Blend Dust Tea Powder Online - 3 Roses 100g Pack"
    assert len(long_title) > 60
    assert "3 Roses" in long_title[60:]

    class FakeDDGS:
        def __init__(self, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def images(self, query, max_results=10, **kwargs):
            return [{"title": long_title, "image": "https://img.example.com/3r.jpg", "url": "https://shop.example.com/3r"}]

    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    provider = DDGSImageProvider(timeout=5.0)
    provider._min_interval = 0.0
    qi = process_query("3 roses 100g")

    res = asyncio.run(provider.search(None, "3 roses 100g", qi, limit=5))
    assert len(res) == 1
    assert "3 Roses 100g" in res[0]["product_name"]
    ranked = rank_and_filter_results(res, qi, limit=5)
    assert len(ranked) == 1
    assert ranked[0].brand == "3 Roses"


def test_telemetry_reports_accurate_counts_on_zero_results(monkeypatch):
    events = []

    def capture(event, **fields):
        events.append((event, fields))

    monkeypatch.setattr(mgr_mod, "log_search_event", capture)
    monkeypatch.setattr(search_mod, "log_search_event", capture)

    mgr = mgr_mod.ImageSearchManager()
    # Return 10 raw candidates that all fail brand matching
    bad_raw = [
        _item(f"Generic number 3 graphic {i}", url=f"https://img.example.com/{i}.jpg")
        for i in range(10)
    ]

    async def fake_search_batch(configs, client, query, query_info, limit):
        if configs and configs[0].name == "DDGS Images":
            return bad_raw
        return []

    monkeypatch.setattr(mgr, "_search_batch", fake_search_batch)

    svc = search_mod.ImageSearchService()
    svc.manager = mgr

    resp = asyncio.run(svc.search("3 roses 100g", limit=5))
    assert resp.total_results == 0
    assert resp.results == []

    complete_events = [f for e, f in events if e == "search_complete"]
    assert complete_events
    assert "final_count" not in complete_events[-1]
    assert complete_events[-1]["raw_candidate_count"] == 10
    assert complete_events[-1]["accepted_candidate_count"] == 0

    response_events = [f for e, f in events if e == "search_response"]
    assert response_events
    assert response_events[-1]["status"] == "zero_results"
    assert response_events[-1]["final_count"] == 0
    assert response_events[-1]["results"] == 0
    assert response_events[-1]["raw_candidate_count"] == 10
