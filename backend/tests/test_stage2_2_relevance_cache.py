import pytest

from app.services.query_processor import process_query
from app.services.image_ranker import rank_and_filter_results, calculate_relevance
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


@pytest.mark.parametrize(
    "query, item, expect_match_type, expect_above_threshold",
    [
        ("tomato", {"product_name": "Fresh Tomatoes", "brand": None, "category": "Fruits and Vegetables", "source": "DDGS Images", "is_unbranded": True}, "exact_product", True),
        ("tomato", {"product_name": "Tomato Ketchup", "brand": None, "category": "Beverages and Snacks", "source": "DDGS Images", "is_unbranded": True}, "generic_keyword", False),
        ("tomato ketchup", {"product_name": "Tomato Ketchup", "brand": None, "category": "Beverages and Snacks", "source": "DDGS Images", "is_unbranded": True}, "exact_product", True),
        ("Aavin paal", {"product_name": "Aavin Milk", "brand": "Aavin", "category": "Packaged Groceries", "source": "Open Food Facts", "is_unbranded": False}, "exact_product", True),
        ("Aavin paal", {"product_name": "Parle Milk", "brand": "Parle", "category": "Beverages and Snacks", "source": "Open Food Facts", "is_unbranded": False}, "generic_keyword", False),
        ("manjal podi", {"product_name": "Turmeric Powder", "brand": None, "category": "Packaged Groceries", "source": "Open Food Facts", "is_unbranded": True}, "exact_product", True),
    ],
)
def test_relevance_scoring(query, item, expect_match_type, expect_above_threshold):
    q = process_query(query)
    rel, match_type = calculate_relevance(item, q)
    assert match_type == expect_match_type, (query, match_type, rel)
    if expect_above_threshold:
        assert is_relevant_score(rel), (query, rel)
    else:
        assert not is_relevant_score(rel), (query, rel)


def test_unbranded_fresh_produce_prioritized():
    q = process_query("thakkali")
    items = [
        {"image_url": "https://example.com/ketchup.jpg", "product_name": "Tomato Ketchup", "brand": None, "category": "Beverages and Snacks", "source": "DDGS Images", "is_unbranded": True},
        {"image_url": "https://example.com/tomato.jpg", "product_name": "Fresh Tomatoes", "brand": None, "category": "Fruits and Vegetables", "source": "DDGS Images", "is_unbranded": True},
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    # A plain tomato query must not accept tomato ketchup.
    assert len(ranked) == 1
    assert ranked[0].image_url == "https://example.com/tomato.jpg"
    assert ranked[0].match_type == "exact_product"


def test_ranker_uses_single_threshold():
    q = process_query("thakkali")
    assert MIN_RELEVANCE_THRESHOLD == 0.70


def test_threshold_boundary():
    assert not is_relevant_score(0.69)
    assert is_relevant_score(0.70)
    assert is_relevant_score(0.71)
