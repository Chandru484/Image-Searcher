"""Fresh-produce product-identity regression tests.

A fresh-produce query must match the actual product words, not just one
modifier. "dragon fruit" must not accept mythical dragon artwork, while
legitimate dragon-fruit produce and other fresh-product searches keep working.
"""

from app.services.image_ranker import calculate_relevance, rank_and_filter_results
from app.services.query_processor import process_query
from app.thresholds import is_relevant_score


def _ddgs(name, category="General"):
    return {
        "product_name": name,
        "brand": None,
        "category": category,
        "source": "DDGS Images",
        "image_url": "https://example.com/x.jpg",
        "is_unbranded": True,
    }


# Real titles observed in production for "dragon fruit" / "dragon fruit fresh".
DRAGON_ART_TITLES = [
    "Close Up Dragon Face, Realistic digital art, Rainbow Dragon, 3d Render",
    "Dragon Digital Download Animal Decor Wall Art Dragon Print",
    "Premium Photo | The dragon is a mythical creature with wings",
    "Dragon Desktop Wallpapers - 4k, HD Backgrounds",
    "Is Dragon Plant Toxic to Cats? Expert Answers and Advice",
    "A painting of a dragon flying through the sky with clouds",
    "A golden dragon with a red eye is flying through the sky",
]


def test_dragon_fruit_rejects_dragon_artwork():
    q = process_query("dragon fruit")
    for title in DRAGON_ART_TITLES:
        score, match_type = calculate_relevance(_ddgs(title), q)
        assert not is_relevant_score(score), (title, score, match_type)


def test_dragon_fruit_fresh_rejects_dragon_artwork():
    q = process_query("dragon fruit fresh")
    for title in DRAGON_ART_TITLES:
        score, match_type = calculate_relevance(_ddgs(title), q)
        assert not is_relevant_score(score), (title, score, match_type)


def test_dragon_fruit_1kg_rejects_dragon_artwork():
    q = process_query("dragon fruit 1kg")
    for title in DRAGON_ART_TITLES:
        score, match_type = calculate_relevance(_ddgs(title), q)
        assert not is_relevant_score(score), (title, score, match_type)


def test_dragon_fruit_accepts_real_produce():
    for query in ("dragon fruit", "dragon fruit fresh", "dragon fruit 1kg"):
        q = process_query(query)
        for title in (
            "Dragon Fruit",
            "Fresh Dragon Fruit Whole",
            "Dragon Fruit 1kg Pack",
            "Pitaya Dragon Fruit",
        ):
            score, _ = calculate_relevance(_ddgs(title), q)
            assert is_relevant_score(score), (query, title, score)


def test_dragon_art_dropped_by_rank_and_filter():
    q = process_query("dragon fruit")
    items = [_ddgs(t) for t in DRAGON_ART_TITLES] + [
        _ddgs("Fresh Dragon Fruit", category="Fruits and Vegetables"),
    ]
    ranked = rank_and_filter_results(items, q, limit=5)
    assert [r.product_name for r in ranked] == ["Fresh Dragon Fruit"]


# ------------------------------------- legitimate fresh-product regressions

def test_tomato_accepts_fresh_tomatoes_rejects_ketchup():
    q = process_query("tomato")
    good, _ = calculate_relevance(
        _ddgs("Fresh Tomatoes", category="Fruits and Vegetables"), q
    )
    bad, _ = calculate_relevance(
        _ddgs("Tomato Ketchup", category="Beverages and Snacks"), q
    )
    assert is_relevant_score(good)
    assert not is_relevant_score(bad)


def test_thakkali_still_matches_tomato():
    q = process_query("thakkali")
    score, _ = calculate_relevance(
        _ddgs("Tomato", category="Fruits and Vegetables"), q
    )
    assert is_relevant_score(score)


def test_fresh_turmeric_product_form_rules_unchanged():
    q = process_query("fresh turmeric")
    good, _ = calculate_relevance(
        _ddgs("Fresh Turmeric Root", category="Packaged Groceries"), q
    )
    bad, _ = calculate_relevance(
        _ddgs("Turmeric Powder", category="Packaged Groceries"), q
    )
    assert is_relevant_score(good)
    assert not is_relevant_score(bad)


def test_single_word_fresh_query_unchanged():
    q = process_query("tomato")
    score, match_type = calculate_relevance(
        _ddgs("Tomato", category="Fruits and Vegetables"), q
    )
    assert match_type == "exact_product"
    assert score >= 0.95


def test_branded_query_unaffected():
    q = process_query("Aavin Milk")
    score, match_type = calculate_relevance(
        {
            "product_name": "Aavin Milk",
            "brand": "Aavin",
            "category": "Packaged Groceries",
            "source": "Open Food Facts",
            "image_url": "https://example.com/x.jpg",
            "is_unbranded": False,
        },
        q,
    )
    assert match_type == "exact_product"
    assert score >= 0.95
