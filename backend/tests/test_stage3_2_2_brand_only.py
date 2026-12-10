"""Stage 3.2.2 - brand-only regression matrix (P1).

These tests lock in the current scoring behaviour. No scoring rule is changed
here. They verify that a brand match is treated separately from an exact
product match, and that legitimate size/packaging variations still pass.
"""

import pytest

from app.services.image_ranker import calculate_relevance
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


# --------------------------------------------------------- brand-only matrix
#
# expected_relevant: the result passes MIN_RELEVANCE_THRESHOLD.
# expected_exact:    match_type == "exact_product".

BRAND_MATRIX = [
    # query, title, brand, expected_relevant, expected_exact
    ("Aavin", "Aavin Milk", "Aavin", True, False),
    ("Aavin", "Aavin Ghee", "Aavin", True, False),
    ("Parle", "Parle-G Biscuits", "Parle", True, False),
    ("Parle", "Parle Milk", "Parle", True, False),
    ("Parle-G", "Parle-G Biscuits", "Parle", True, True),
    ("Parle-G", "Parle Milk", "Parle", False, False),
    ("Colgate", "Colgate Toothpaste", "Colgate", True, False),
    ("Colgate", "Colgate Charcoal Toothpaste", "Colgate", True, False),
    ("Aavin Milk", "Aavin Milk 500ml", "Aavin", True, True),
    ("Aavin Milk", "Aavin Curd", "Aavin", False, False),
    ("Aavin Milk Powder", "Aavin Milk Powder", "Aavin", True, True),
    ("Aavin Milk Powder", "Aavin Milk", "Aavin", False, False),
    ("Amul", "Amul Butter", "Amul", True, False),
    ("Amul Milk", "Amul Butter", "Amul", False, False),
]


@pytest.mark.parametrize("query, title, brand, expected_relevant, expected_exact", BRAND_MATRIX)
def test_brand_only_matrix(query, title, brand, expected_relevant, expected_exact):
    query_info = process_query(query)
    relevance, match_type = calculate_relevance(_branded(title, brand), query_info)

    assert is_relevant_score(relevance) is expected_relevant, (
        query, title, relevance, match_type
    )
    if expected_relevant and expected_exact:
        assert match_type == "exact_product", (query, title, match_type)
    if not expected_exact:
        assert match_type != "exact_product", (query, title, match_type)


def test_brand_only_queries_are_classified_as_brand_only():
    for brand in ("Aavin", "Parle", "Colgate", "Amul"):
        query_info = process_query(brand)
        assert query_info.is_brand_only is True, brand
        assert query_info.product_terms == [], brand


def test_brand_only_never_claims_exact_product():
    # A broad brand query has no product identity, so no result of that brand
    # may be marked as an exact product match.
    for brand in ("Aavin", "Parle", "Colgate", "Amul"):
        query_info = process_query(brand)
        relevance, match_type = calculate_relevance(
            _branded(f"{brand} Special Pack", brand), query_info
        )
        assert match_type != "exact_product", (brand, match_type)
        assert is_relevant_score(relevance), (brand, relevance)


def test_parle_g_is_a_product_specific_query():
    # "Parle-G" carries product words of its own and must not be brand-only.
    query_info = process_query("Parle-G")
    assert query_info.is_brand_only is False
    assert query_info.identity_phrase == "parle-g"


# ------------------------------------- unknown brand not falsely rejected

def test_unknown_brand_is_not_rejected_when_product_matches():
    # Provider has no brand data for the result, but the product evidence is
    # correct. The result must not be rejected only because the brand is unknown.
    query_info = process_query("Aavin Milk")
    result = {
        "product_name": "Milk 500ml",
        "brand": None,
        "category": "Packaged Groceries",
        "source": "Open Food Facts",
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": False,
    }
    relevance, match_type = calculate_relevance(result, query_info)
    assert is_relevant_score(relevance), (relevance, match_type)
    assert match_type != "exact_product"


def test_unknown_brand_wrong_product_is_rejected():
    query_info = process_query("Aavin Milk")
    result = {
        "product_name": "Curd 500g",
        "brand": None,
        "category": "Packaged Groceries",
        "source": "Open Food Facts",
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": False,
    }
    relevance, _ = calculate_relevance(result, query_info)
    assert not is_relevant_score(relevance)


# ------------------------------------- size / packaging variations survive

def test_size_and_packaging_variations_keep_branded_match():
    query_info = process_query("Aavin Milk")
    for title in ("Aavin Milk 500ml", "Aavin Milk 1L Tetra Pack", "Aavin Milk Pouch 200ml"):
        relevance, match_type = calculate_relevance(_branded(title, "Aavin"), query_info)
        assert is_relevant_score(relevance), (title, relevance)
        assert match_type == "exact_product", (title, match_type)


# ------------------------------------- Tamil / Tanglish brand-only queries

def test_tamil_brand_only_query():
    query_info = process_query("ஆவின்")  # "Aavin"
    assert query_info.detected_language == "tamil"
    assert query_info.brand == "Aavin"
    assert query_info.is_brand_only is True

    relevance, match_type = calculate_relevance(_branded("Aavin Milk", "Aavin"), query_info)
    assert is_relevant_score(relevance)
    assert match_type == "same_brand"


def test_tamil_product_brand_query():
    query_info = process_query("ஆவின் பால்")  # "Aavin Milk"
    assert query_info.brand == "Aavin"
    relevance, match_type = calculate_relevance(
        _branded("Aavin Curd", "Aavin"), query_info
    )
    assert not is_relevant_score(relevance)


def test_tanglish_brand_only_query():
    query_info = process_query("sakthi")  # -> "Sakthi"
    assert query_info.detected_language == "tanglish"
    assert query_info.brand == "Sakthi"
    assert query_info.is_brand_only is True

    relevance, match_type = calculate_relevance(
        _branded("Sakthi Sambar Powder", "Sakthi"), query_info
    )
    assert is_relevant_score(relevance)
    assert match_type == "same_brand"


def test_tamil_brand_only_is_not_exact():
    query_info = process_query("கோல்கேட்")  # "Colgate"
    assert query_info.brand == "Colgate"
    relevance, match_type = calculate_relevance(
        _branded("Colgate Toothpaste", "Colgate"), query_info
    )
    assert is_relevant_score(relevance)
    assert match_type != "exact_product"
    assert relevance >= MIN_RELEVANCE_THRESHOLD
