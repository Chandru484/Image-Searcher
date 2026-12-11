"""Stage 3.62B — package-size tokens never establish product identity.

Business contract: a branded query requires affirmative brand evidence and
compatible product-category evidence; a package size ("600ml") is quantity,
not identity. Conflicting sizes mark a different variant.
"""

import pytest

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import process_query
from app.thresholds import MIN_RELEVANCE_THRESHOLD, is_relevant_score


def _item(name, brand=None, category="General", source="DDGS Images", **kw):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        **kw,
    }


def _score(query, item):
    q = process_query(query)
    return calculate_relevance(item, q)


# ------------------------------------------------- the reported false positive

def test_bovonto_rejects_indonesian_bicycle_bottle():
    """The exact Stage 3.62A false positive: '600ml' alone must not match."""
    rel, _ = _score(
        "Bovonto 600ml",
        _item("BOTOL MINUM SEPEDA PRO 600ML BIDON BLACK"),
    )
    assert not is_relevant_score(rel)


def test_bovonto_rejects_unrelated_same_size_product():
    rel, _ = _score("Bovonto 600ml", _item("Tata Salt 600ml"))
    assert not is_relevant_score(rel)


def test_bovonto_rejects_soft_drink_same_size():
    rel, _ = _score("Bovonto 600ml", _item("Thumbs Up Cola 600ml"))
    assert not is_relevant_score(rel)


# ------------------------------------------------------- genuine Bovonto hits

def test_genuine_bovonto_600ml_accepted_as_brand_match():
    rel, match_type = _score(
        "Bovonto 600ml",
        _item("Kalimark Bovonto 600ml Health Drink", brand="Kalimark Bovonto"),
    )
    assert is_relevant_score(rel)
    # Brand + size only: honest brand-level match, never exact_product.
    assert match_type == "same_brand"


def test_bovonto_size_variant_conflict_rejected():
    rel, _ = _score("Bovonto 600ml", _item("Kalimark Bovonto 750ml"))
    assert not is_relevant_score(rel)


def test_bovonto_smaller_variant_conflict_rejected():
    rel, _ = _score("Bovonto 600ml", _item("Bovonto Bottle 300ml"))
    assert not is_relevant_score(rel)


def test_bovonto_spaced_size_still_matches():
    rel, _ = _score("Bovonto 600ml", _item("Real Bovonto 600 ml Pack"))
    assert is_relevant_score(rel)


def test_bovonto_litre_equivalence():
    # '1l' and '1000ml' are the same measure; not a conflict.
    rel, _ = _score("Bovonto 1l", _item("Kalimark Bovonto 1000ml"))
    assert is_relevant_score(rel)


# ------------------------------------------- other brands, same-size lookalikes

def test_named_brand_rejects_same_size_unrelated_product():
    rel, _ = _score("Aachi chilli powder", _item("Botol Minum 100g"))
    assert not is_relevant_score(rel)


def test_aachi_chilli_powder_genuine_accepted():
    rel, _ = _score(
        "Aachi chilli powder",
        _item("Aachi Chilli Powder", brand="Aachi"),
    )
    assert is_relevant_score(rel)


# ------------------------------------------------------- generic queries safe

@pytest.mark.parametrize(
    "query,title,category",
    [
        ("tomato", "Fresh Tomatoes", "Fruits and Vegetables"),
        ("garlic", "Fresh Garlic Bulbs", "Fruits and Vegetables"),
        ("rice", "Rice Grains", "Packaged Groceries"),
    ],
)
def test_generic_queries_unaffected(query, title, category):
    rel, _ = _score(query, _item(title, category=category))
    assert is_relevant_score(rel)


def test_size_only_query_returns_nothing():
    # A bare size carries no product identity at all.
    rel, _ = _score("600ml", _item("BOTOL MINUM SEPEDA PRO 600ML"))
    assert not is_relevant_score(rel)


def test_compound_word_identity_preserved():
    rel, _ = _score(
        "colgate paste",
        _item("Colgate Toothpaste 100g", brand="Colgate"),
    )
    assert is_relevant_score(rel)


def test_fresh_vs_processed_preserved():
    rel, _ = _score(
        "turmeric",
        _item("Turmeric Powder 100g", category="Spices"),
    )
    assert not is_relevant_score(rel)
