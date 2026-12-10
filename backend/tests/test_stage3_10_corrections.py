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


# ---- P1: sesame oil / gingelly oil synonym (same product, narrow alias) --

def test_sesame_query_matches_gingelly_title_branded():
    q = process_query("Patanjali Sesame Oil")
    score, match_type = calculate_relevance(
        _item("Patanjali Gingelly Oil 200ml", brand="Patanjali",
              source="Open Food Facts"), q
    )
    assert match_type == "exact_product"
    assert score >= MIN_RELEVANCE_THRESHOLD


def test_sesame_query_matches_gingelly_title_generic():
    q = process_query("sesame oil")
    score, match_type = calculate_relevance(
        _item("Gingelly Oil 1L Bottle"), q
    )
    assert is_relevant_score(score)


def test_gingelly_query_matches_sesame_title_generic():
    q = process_query("gingelly oil")
    score, match_type = calculate_relevance(
        _item("Pure Sesame Oil 500ml"), q
    )
    assert is_relevant_score(score)


def test_other_oils_do_not_become_sesame_exact():
    # The synonym must not let groundnut/coconut/sunflower oil pass as
    # the requested sesame-oil product.
    q = process_query("Patanjali Sesame Oil")
    for title in ("Patanjali Groundnut Oil", "Patanjali Coconut Oil",
                  "Patanjali Sunflower Oil"):
        score, match_type = calculate_relevance(
            _item(title, brand="Patanjali", source="Open Food Facts"), q
        )
        assert match_type != "exact_product"
        assert score < MIN_RELEVANCE_THRESHOLD, (title, score, match_type)


# ---- Characterization: recorded visual-evaluation defects ---------------
# P2 Colgate / Aavin r4 / sesame-oil label-1 cases are image-content
# ambiguities, not ranking defects; titles already score correctly.
# These tests pin the current (correct) ranking behaviour.

def test_colgate_toothpaste_titles_still_exact():
    q = process_query("Colgate Toothpaste")
    for title in ("Colgate white teeth toothpaste",
                  "Triple action mint toothpaste"):
        score, match_type = calculate_relevance(
            _item(title, brand="Colgate",
                  category="Personal Care", source="Open Beauty Facts"), q
        )
        assert match_type == "exact_product"
        assert score >= MIN_RELEVANCE_THRESHOLD


def test_aavin_full_cream_milk_listing_still_exact():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        _item("aavin Full Cream Milk Price in India - Buy aavin Full Cream Milk",
              source="DDGS Images"), q
    )
    assert match_type == "exact_product"


def test_sesame_oil_titles_unchanged():
    # Recorded sesame-oil titles already ranked exact_product; the synonym
    # must not disturb them.
    for query in ("நல்லெண்ணெய்", "nallennai"):
        q = process_query(query)
        assert q.normalized_query == "sesame oil"
        score, match_type = calculate_relevance(
            _item("White Sesame Oil – Soam"), q
        )
        assert match_type == "exact_product"
        assert score >= MIN_RELEVANCE_THRESHOLD
