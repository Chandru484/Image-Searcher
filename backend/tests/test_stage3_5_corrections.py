import pytest

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import (
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_PERSONAL_CARE,
    process_query,
)
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def _item(name, brand=None, category=CATEGORY_PACKAGED_GROCERIES, source="DDGS Images"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": brand is None,
    }


# ---------------- Correction A: mockups never claim exact_product ----------

@pytest.mark.parametrize(
    "query, title",
    [
        ("Milk", "Milk carton blank packaging mockup isolated on white"),
        ("paal", "Milk packaging design template for dairy brand"),
        ("பால்", "Milk blank packaging pouch design"),
        ("Milk", "White milk pack blank design packaging mockup isolated on white background"),
    ],
)
def test_generic_query_mockup_never_exact(query, title):
    q = process_query(query)
    assert q.normalized_query == "milk"
    score, match_type = calculate_relevance(_item(title), q)
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


def test_milk_genuine_product_still_exact():
    q = process_query("Milk")
    score, match_type = calculate_relevance(
        _item("Fresh Cow Milk 500ml Bottle", category=CATEGORY_PACKAGED_GROCERIES), q
    )
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


def test_white_background_product_photo_still_exact():
    # A plain product photo on a white background is not mockup evidence.
    q = process_query("Milk")
    score, match_type = calculate_relevance(
        _item("Milk Packet on White Background", category=CATEGORY_PACKAGED_GROCERIES), q
    )
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


def test_aavin_milk_genuine_packaging_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin Standardized Milk 500ml", brand="Aavin"), q
    )
    assert match_type == "exact_product"
    assert score >= 0.90


def test_aavin_milk_mockup_not_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin milk carton blank packaging mockup", brand="Aavin"), q
    )
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


def test_same_brand_wrong_product_rejected():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin Ghee 1L", brand="Aavin"), q
    )
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


# ---------------- Correction B: new brand catalog entries -----------------

def test_sunsilk_shampoo_resolves_brand():
    q = process_query("Sunsilk Shampoo")
    assert q.brand == "Sunsilk"
    assert q.category == CATEGORY_PERSONAL_CARE
    assert "shampoo" in q.cleaned_terms
    assert not q.is_brand_only


def test_india_gate_basmati_rice_resolves_brand():
    q = process_query("India Gate Basmati Rice")
    assert q.brand == "India Gate"
    assert q.category == CATEGORY_PACKAGED_GROCERIES
    assert set(q.product_terms) == {"basmati", "rice"}
    assert not q.is_brand_only
