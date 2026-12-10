import pytest

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import (
    CATEGORY_BABY_CARE,
    CATEGORY_FROZEN_RTE,
    CATEGORY_PACKAGED_GROCERIES,
    process_query,
)
from app.thresholds import MIN_RELEVANCE_THRESHOLD


def _item(name, brand=None, category="Packaged Groceries", source="DDGS Images"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source if brand else "DDGS Images",
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": brand is None,
    }


# ---------------- Baby Care category --------------------------------------

@pytest.mark.parametrize(
    "query",
    ["Diapers", "Baby Wipes", "Baby Shampoo", "Baby Lotion", "Baby Powder",
     "Infant Formula", "Formula Milk", "Cerelac", "Baby Food"],
)
def test_baby_care_category(query):
    q = process_query(query)
    assert q.category == CATEGORY_BABY_CARE, (query, q.category)
    assert not q.is_fresh_produce


def test_bare_milk_stays_packaged_groceries():
    q = process_query("Milk")
    assert q.category == CATEGORY_PACKAGED_GROCERIES


def test_aavin_milk_not_baby_care():
    q = process_query("Aavin Milk")
    assert q.category == CATEGORY_PACKAGED_GROCERIES
    assert q.brand == "Aavin"


def test_baby_shampoo_beats_personal_care():
    q = process_query("baby shampoo")
    assert q.category == CATEGORY_BABY_CARE


def test_plain_shampoo_stays_personal_care():
    q = process_query("shampoo")
    assert q.category == "Personal Care"


# ---------------- Frozen / Ready-to-Eat ------------------------------------

@pytest.mark.parametrize(
    "query",
    ["Frozen Peas", "Frozen Corn", "Frozen Vegetables", "Frozen Parotta",
     "Ready Meal", "Ready-to-Eat", "Microwave Meal", "Momos", "Pizza"],
)
def test_frozen_rte_category(query):
    q = process_query(query)
    assert q.category == CATEGORY_FROZEN_RTE, (query, q.category)
    assert not q.is_fresh_produce


def test_frozen_peas_not_fresh_produce():
    q = process_query("frozen peas")
    assert q.category == CATEGORY_FROZEN_RTE
    assert not q.is_fresh_produce


def test_fresh_peas_stay_produce():
    q = process_query("peas")
    assert q.is_fresh_produce
    assert q.category == "Fruits and Vegetables"


def test_instant_noodles_stays_snacks():
    q = process_query("instant noodles")
    assert q.category == "Beverages and Snacks"


# ---------------- Tamil / Tanglish coverage --------------------------------

@pytest.mark.parametrize(
    "query, expected_norm",
    [
        ("குழந்தை டயப்பர்", "baby diaper"),
        ("குழந்தை பால்", "baby milk"),
        ("உறைந்த peas".replace(" peas", " காய்கறி"), "frozen vegetables"),
        ("frozan peas", "frozen peas"),
    ],
)
def test_baby_frozen_language_aliases(query, expected_norm):
    q = process_query(query)
    assert q.normalized_query == expected_norm


def test_tamil_baby_diaper_category():
    q = process_query("குழந்தை டயப்பர்")
    assert q.category == CATEGORY_BABY_CARE
    assert q.detected_language == "tamil"


def test_tamil_frozen_vegetables_category():
    q = process_query("உறைந்த காய்கறி")
    assert q.category == CATEGORY_FROZEN_RTE
    assert q.detected_language == "tamil"
    assert not q.is_fresh_produce


# ---------------- Ambiguous brand keys --------------------------------------

@pytest.mark.parametrize("word", ["hit", "wheel", "vim", "rin", "comfort",
                                   "naga", "anil", "leo", "slice", "perk",
                                   "munch", "boost"])
def test_ambiguous_brand_bare_query_is_generic(word):
    q = process_query(word)
    assert q.brand is None, (word, q.brand)
    assert q.category == "Other"


@pytest.mark.parametrize(
    "query, brand",
    [
        ("hit mosquito repellent", "HIT"),
        ("anil semiya", "Anil"),
        ("munch biscuits", "Nestle"),
        ("boost drink", "Boost"),
        ("vim detergent", "Vim"),
        ("wheel detergent", "Wheel"),
        ("rin detergent", "Rin"),
        ("comfort detergent", "Comfort"),
        ("leo coffee", "Leo"),
        ("slice cheese", None),       # 'cheese' is not a snacks keyword -> generic
        ("naga chilli", None),        # chilli variety ambiguity -> generic
        ("perk", None),               # bare perk -> generic
    ],
)
def test_ambiguous_brand_context(query, brand):
    q = process_query(query)
    assert q.brand == brand, (query, q.brand)


def test_parle_g_identity_preserved():
    q = process_query("Parle-G Biscuits")
    assert q.brand == "Parle"
    assert q.identity_phrase == "parle-g"


def test_brand_only_never_exact_product():
    # A brand-only query must not produce exact_product matches.
    q = process_query("Aavin")
    score, match_type = calculate_relevance(
        _item("Aavin Curd", brand="Aavin", source="Open Food Facts"), q
    )
    assert match_type == "same_brand"
    assert match_type != "exact_product"
