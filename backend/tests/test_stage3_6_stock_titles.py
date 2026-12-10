import pytest

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import (
    CATEGORY_PACKAGED_GROCERIES,
    process_query,
)
from app.thresholds import MIN_RELEVANCE_THRESHOLD


def _item(name, brand=None, category=CATEGORY_PACKAGED_GROCERIES, source="DDGS Images"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": brand is None,
    }


MILK_QUERY = process_query("Milk")


# ------------- Confirmed stock-asset false positives ----------------------

@pytest.mark.parametrize(
    "title",
    [
        "Milk Carton Isolated on White Background Stock Illustration",
        "Milk Packaging Vector Illustration",
        "Milk Carton Clipart",
        "Milk Bottle Stock Vector",
        "Milk Tetra Pack Vector Graphic",
    ],
)
def test_generic_milk_stock_asset_not_exact(title):
    score, match_type = calculate_relevance(_item(title), MILK_QUERY)
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


# ------------- Genuine product photos must be preserved -------------------

@pytest.mark.parametrize(
    "title",
    [
        "Milk Bottle Stock Photo",
        "Milk Product Photography",
        "Real Milk Packet Product Image",
        "Fresh Milk Carton Product Photograph",
        "Milk Packet on White Background",
        "Aavin Full Cream Milk 500ml Packet",
    ],
)
def test_generic_milk_genuine_photo_still_exact(title):
    score, match_type = calculate_relevance(_item(title), MILK_QUERY)
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


def test_aavin_milk_genuine_product_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin Standardized Milk 500ml", brand="Aavin"), q
    )
    assert match_type == "exact_product"
    assert score >= 0.90


def test_aavin_milk_stock_illustration_not_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin Milk Stock Illustration", brand="Aavin"), q
    )
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


def test_aavin_milk_white_background_packaging_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("Aavin Milk Packet on White Background", brand="Aavin"), q
    )
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


# ------------- Stage 3.5 behaviour preserved ------------------------------

def test_stage35_mockup_still_rejected():
    score, match_type = calculate_relevance(
        _item("White milk pack blank design packaging mockup isolated on white background"),
        MILK_QUERY,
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
