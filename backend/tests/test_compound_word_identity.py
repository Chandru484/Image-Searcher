"""Compound-word product identity matching.

Registered compounds (currently only "toothpaste") expose their parts for
product-identity and evidence matching, so "colgate paste" and
"tooth paste" can match "Colgate Toothpaste". Matching is never
unrestricted substring or fuzzy matching: "rice" must not match "price".
"""

import pytest

from app.services.image_ranker import calculate_relevance, rank_and_filter_results
from app.services.query_processor import process_query
from app.thresholds import is_relevant_score


def _score(query, product_name, brand=None, category="General",
           is_unbranded=True, source="DDGS Images"):
    q = process_query(query)
    item = {
        "product_name": product_name,
        "brand": brand,
        "category": category,
        "image_url": "https://example.com/img.jpg",
        "source": source,
        "is_unbranded": is_unbranded,
    }
    return calculate_relevance(item, q)


# --------------------------------------------------------- positive cases

def test_colgate_paste_matches_toothpaste_title():
    score, match_type = _score("colgate paste", "Colgate Toothpaste")
    assert is_relevant_score(score)
    assert match_type == "exact_product"


def test_colgate_paste_matches_long_toothpaste_title():
    score, _ = _score("colgate paste", "Colgate Total Deep Clean Toothpaste")
    assert is_relevant_score(score)


def test_tooth_paste_matches_toothpaste_title():
    score, _ = _score("tooth paste", "Colgate Toothpaste")
    assert is_relevant_score(score)


def test_tooth_paste_matches_split_title():
    score, _ = _score("tooth paste", "Tooth Paste Gel")
    assert is_relevant_score(score)


def test_toothpaste_query_matches_split_title():
    # Reverse direction already worked via prefix matching; keep it pinned.
    score, _ = _score("colgate toothpaste", "Colgate Tooth Paste")
    assert is_relevant_score(score)


def test_legitimate_paste_product_still_matches():
    score, _ = _score("ginger paste", "Ginger Paste 100g")
    assert is_relevant_score(score)


# --------------------------------------------------------- negative cases

def test_rice_does_not_match_price():
    score, _ = _score("rice", "Price Tag Sale")
    assert not is_relevant_score(score)


def test_rice_does_not_substring_match_inside_words():
    score, _ = _score("rice", "Price comparison chart")
    assert not is_relevant_score(score)


def test_rice_still_matches_real_rice():
    score, _ = _score("rice", "Basmati Rice")
    assert is_relevant_score(score)


def test_paste_does_not_match_unrelated_product():
    score, _ = _score("colgate paste", "Colgate Lather Shampoo")
    assert not is_relevant_score(score)


def test_compound_does_not_bypass_competing_brand():
    score, _ = _score(
        "colgate paste", "Pepsodent Toothpaste",
        brand="Pepsodent", category="Packaged Groceries",
        is_unbranded=False, source="Open Beauty Facts",
    )
    assert not is_relevant_score(score)


def test_compound_does_not_bypass_variant_conflict():
    score, _ = _score("lactogen 1", "Lactogen 2 Follow-on Formula")
    assert not is_relevant_score(score)


def test_compound_does_not_bypass_negative_product_form():
    score, _ = _score("tomato", "Tomato Ketchup")
    assert not is_relevant_score(score)


def test_compound_does_not_bypass_fresh_identity_gate():
    score, _ = _score(
        "dragon fruit", "Dragon Digital Download Animal Decor Wall Art"
    )
    assert not is_relevant_score(score)


def test_compound_title_does_not_create_false_negative_for_tomato():
    # A toothpaste title must not inject "paste" as negative evidence for a
    # plain "tomato" query via compound parts (raw tokens are kept for
    # negative checks).
    score, _ = _score("tomato", "Fresh Tomato")
    assert is_relevant_score(score)


# ------------------------------------------- Stage 3.56 compound expansion

@pytest.mark.parametrize("query,title", [
    ("dettol hand wash", "Dettol Handwash"),
    ("dettol handwash", "Dettol Hand Wash"),
    ("handwash", "Hand Wash"),
    ("hand wash", "Handwash"),
    ("colgate tooth brush", "Colgate Toothbrush"),
    ("colgate toothbrush", "Colgate Tooth Brush"),
    ("vim dish wash", "Vim Dishwash"),
    ("vim dishwash", "Vim Dish Wash"),
    ("tresemme hair care", "Tresemme Haircare"),
    ("tresemme haircare", "Tresemme Hair Care"),
    ("plum skin care", "Plum Skincare"),
    ("plum skincare", "Plum Skin Care"),
    ("groundnut", "Ground Nut"),
    ("ground nut", "Groundnut"),
    ("sunfloweroil", "Sunflower Oil"),
    ("sunflower oil", "Sunfloweroil"),
    ("milk powder", "Milkpowder"),
    ("milkpowder", "Milk Powder"),
])
def test_registered_compounds_match_both_directions(query, title):
    score, _ = _score(query, title)
    assert is_relevant_score(score), f"{query!r} -> {title!r} scored {score}"


@pytest.mark.parametrize("query,title", [
    # Negative product forms must still reject compound titles.
    ("milk", "Milkpowder"),
    ("milk", "Milk Powder"),
    ("milk powder", "Fresh Milk"),
    ("milkpowder", "Fresh Milk"),
    ("fresh milk", "Milk Powder"),
    ("fresh milk", "Milkpowder"),
    ("sunfloweroil", "Engine Oil"),
    ("sunflower oil", "Engine Oil"),
    ("milkpowder", "Condensed Milk"),
    # Unrelated products sharing only a generic compound part stay weak.
    ("rice", "Price Tag Sale"),
    ("colgate paste", "Colgate Lather Shampoo"),
    ("colgate paste", "Pepsodent Toothpaste"),
    ("lactogen 1", "Lactogen 2 Follow-on Formula"),
    ("tomato", "Tomato Ketchup"),
])
def test_compound_expansion_preserves_rejections(query, title):
    score, _ = _score(query, title)
    assert not is_relevant_score(score), f"{query!r} -> {title!r} scored {score}"


def test_toothpaste_variant_name_not_treated_as_fresh_form():
    # "Fresh Breath" is a product-line name, not the fresh-produce form:
    # compound evidence keeps "paste" visible so no form conflict fires.
    score, _ = _score("toothpaste", "Colgate Fresh Breath Toothpaste")
    assert is_relevant_score(score)
    score, _ = _score("tooth paste", "Colgate Fresh Breath Toothpaste")
    assert is_relevant_score(score)


# ------------------------------------------------- end-to-end ranker check

def test_ranker_returns_colgate_toothpaste_for_paste_query():
    q = process_query("colgate paste")
    results = [
        {
            "product_name": "Colgate Toothpaste",
            "brand": None,
            "category": "General",
            "image_url": "https://example.com/toothpaste.jpg",
            "source": "DDGS Images",
            "is_unbranded": True,
        },
        {
            "product_name": "Colgate Lather Shampoo",
            "brand": None,
            "category": "General",
            "image_url": "https://example.com/shampoo.jpg",
            "source": "DDGS Images",
            "is_unbranded": True,
        },
    ]
    ranked = rank_and_filter_results(results, q, limit=5)
    assert [r.product_name for r in ranked] == ["Colgate Toothpaste"]
