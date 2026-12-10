import pytest

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import process_query
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def _item(name, brand=None, category="Packaged Groceries", source="DDGS Images"):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source if brand else "DDGS Images",
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": brand is None,
    }


# ---- Language coverage: English / Tamil / Tanglish / spelling variants ---

@pytest.mark.parametrize(
    "query, expected_norm, expected_lang",
    [
        ("Tomato", "tomato", "english"),
        ("தக்காளி", "tomato", "tamil"),
        ("thakkali", "tomato", "tanglish"),
        ("takkali", "tomato", "tanglish"),
        ("Milk", "milk", "english"),
        ("பால்", "milk", "tamil"),
        ("paal", "milk", "tanglish"),
        ("pal", "milk", "tanglish"),
        ("Sesame Oil", "sesame oil", "english"),
        ("gingelly oil", "gingelly oil", "english"),
        ("நல்லெண்ணெய்", "sesame oil", "tamil"),
        ("nallennai", "sesame oil", "tanglish"),
        ("Turmeric Powder", "turmeric powder", "english"),
        ("மஞ்சள் தூள்", "turmeric powder", "tamil"),
        ("manjal podi", "turmeric powder", "tanglish"),
        ("manjal thool", "turmeric powder", "tanglish"),
        ("Coffee", "coffee", "english"),
        ("காபி", "coffee", "tamil"),
        ("kaapi", "coffee", "tanglish"),
        ("Soap", "soap", "english"),
        ("சோப்பு", "soap", "tamil"),
        ("soapu", "soap", "tanglish"),
    ],
)
def test_language_alias_normalization(query, expected_norm, expected_lang):
    q = process_query(query)
    assert q.detected_language == expected_lang
    assert q.normalized_query == expected_norm


# ---- Sesame <-> gingelly equivalence; other oils stay distinct ----------

def test_sesame_gingelly_equivalence_branded():
    q = process_query("Patanjali Sesame Oil")
    score, match_type = calculate_relevance(
        _item("Patanjali Gingelly Oil 200ml", brand="Patanjali",
              source="Open Food Facts"), q
    )
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


@pytest.mark.parametrize("oil", ["Groundnut", "Coconut", "Sunflower", "Mustard"])
def test_other_oils_not_sesame_exact(oil):
    q = process_query("Patanjali Sesame Oil")
    score, match_type = calculate_relevance(
        _item(f"Patanjali {oil} Oil", brand="Patanjali",
              source="Open Food Facts"), q
    )
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


def test_oil_queries_have_distinct_normalized_forms():
    norms = {process_query(f"{o} Oil").normalized_query
             for o in ("Sesame", "Groundnut", "Coconut", "Sunflower", "Mustard")}
    assert len(norms) == 5


# ---- Brand / product identity across benchmark categories ---------------

@pytest.mark.parametrize(
    "query, brand, category",
    [
        ("Aavin Milk", "Aavin", "Packaged Groceries"),
        ("aavin paal", "Aavin", "Packaged Groceries"),
        ("Sunsilk Shampoo", "Sunsilk", "Personal Care"),
        ("India Gate Basmati Rice", "India Gate", "Packaged Groceries"),
        ("Amul Butter", "Amul", "Packaged Groceries"),
        ("Biskit", "Britannia", "Beverages and Snacks"),
    ],
)
def test_branded_query_identity(query, brand, category):
    q = process_query(query)
    assert q.brand == brand
    assert q.category == category
    assert not q.is_brand_only or query == "Biskit"


def test_biskit_is_not_brand_only_when_product_named():
    q = process_query("Biskit Biscuits")
    assert q.brand == "Britannia"
    assert not q.is_brand_only


# ---- Wrong-product rejection --------------------------------------------

@pytest.mark.parametrize(
    "query, title, brand",
    [
        ("Aavin Milk", "Aavin Ghee", "Aavin"),
        ("Aavin Milk", "Amul Milk", "Amul"),
        ("Patanjali Sesame Oil", "Patanjali Turmeric Powder", "Patanjali"),
        ("Sunsilk Shampoo", "Sunsilk Soap", "Sunsilk"),
    ],
)
def test_wrong_product_rejected(query, title, brand):
    cat = "Personal Care" if "Sunsilk" in query or "soap" in title.lower() else "Packaged Groceries"
    score, match_type = calculate_relevance(
        _item(title, brand=brand, category=cat, source="Open Food Facts"),
        process_query(query),
    )
    assert match_type != "exact_product"
    assert score < MIN_RELEVANCE_THRESHOLD


# ---- Stage 3.11 fixes: processed-food terms and brand alias -------------

@pytest.mark.parametrize(
    "query",
    ["potato chips", "apple juice", "tomato ketchup", "instant noodles"],
)
def test_processed_food_not_fresh_produce(query):
    q = process_query(query)
    assert not q.is_fresh_produce


@pytest.mark.parametrize("query", ["fresh potato", "green peas", "drumstick"])
def test_genuine_produce_stays_fresh(query):
    q = process_query(query)
    assert q.is_fresh_produce
    assert q.category == "Fruits and Vegetables"


def test_biskit_brand_and_category():
    q = process_query("Biskit")
    assert q.brand == "Britannia"
    assert q.category == "Beverages and Snacks"
