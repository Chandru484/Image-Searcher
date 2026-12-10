import pytest
from app.services.query_processor import process_query, CATEGORY_PACKAGED_GROCERIES
from app.services.image_ranker import calculate_relevance, rank_and_filter_results


def test_exact_product_and_brand_match():
    query_info = process_query("Tata Salt")
    item = {
        "product_name": "Tata Salt Vacuum Evaporated",
        "brand": "Tata",
        "category": CATEGORY_PACKAGED_GROCERIES,
        "image_url": "https://example.com/tatasalt.jpg",
    }
    score, match_type = calculate_relevance(item, query_info)
    assert match_type == "exact_product"
    assert score >= 0.95


def test_exact_single_item_match():
    query_info = process_query("Apple")
    item = {
        "product_name": "Red Apple Fruit",
        "brand": None,
        "category": "Fruits and Vegetables",
        "image_url": "https://example.com/apple.jpg",
    }
    score, match_type = calculate_relevance(item, query_info)
    assert match_type == "exact_product"
    assert score >= 0.90


def test_same_brand_different_product():
    # Stage 3.2.1: brand match alone is not product identity.
    query_info = process_query("Tata Salt")
    item = {
        "product_name": "Tata Sampann Chana Dal",
        "brand": "Tata",
        "category": CATEGORY_PACKAGED_GROCERIES,
        "image_url": "https://example.com/tatadal.jpg",
    }
    score, match_type = calculate_relevance(item, query_info)
    assert match_type != "exact_product"
    assert score < 0.70


def test_category_match():
    query_info = process_query("Tomato")
    item = {
        "product_name": "Fresh Organic Vegetable Basket",
        "brand": None,
        "category": "Fruits and Vegetables",
        "image_url": "https://example.com/veg.jpg",
    }
    score, match_type = calculate_relevance(item, query_info)
    assert match_type in ("category_match", "generic_keyword")
    assert score >= 0.45


def test_rank_and_filter_limits_to_five():
    query_info = process_query("Parle-G")
    raw_items = [
        {
            "product_name": f"Parle-G Pack variant {i}",
            "brand": "Parle",
            "category": "Beverages and Snacks",
            "image_url": f"https://example.com/parle_{i}.jpg",
            "thumbnail_url": f"https://example.com/thumb_{i}.jpg",
            "source": "Open Food Facts",
        }
        for i in range(10)
    ]
    ranked = rank_and_filter_results(raw_items, query_info, limit=5)
    assert len(ranked) == 5
    assert all(item.match_type == "exact_product" for item in ranked)
    assert ranked[0].relevance >= ranked[-1].relevance
