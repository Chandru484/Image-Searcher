"""Cache re-scoring regression tests.

Cached MongoDB image entries must be evaluated against the current ranking
logic, so relevance scores stored by older ranking rules cannot bypass the
live contract (for example the Stage 3.40 fresh-produce identity gate).
"""

from app.database.mongodb import filter_cached_images
from app.services.query_processor import process_query


def _cached(name, relevance, source="DDGS Images", category="General",
            brand=None, unbranded=True, url="https://example.com/x.jpg", **extra):
    entry = {
        "product_name": name,
        "brand": brand,
        "category": category,
        "image_url": url,
        "source": source,
        "is_unbranded": unbranded,
        "match_type": "exact_product",
        "license": "test-license",
        "creator": "test-creator",
    }
    if relevance is not None:
        entry["relevance"] = relevance
    entry.update(extra)
    return entry


DRAGON_ART = (
    "Close Up Dragon Face, Realistic digital art, Rainbow Dragon, 3d Render"
)


# ------------------------------------ 1. stale high score cannot bypass gate

def test_cached_dragon_art_with_stale_090_is_rejected():
    """Dragon artwork cached at 0.90 must be dropped for 'dragon fruit'."""
    images = [_cached(DRAGON_ART, relevance=0.90)]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("dragon fruit")
    )
    assert kept == []


def test_cached_dragon_art_without_relevance_is_also_rejected():
    images = [_cached(DRAGON_ART, relevance=None)]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("dragon fruit fresh")
    )
    assert kept == []


# ------------------------------------------------- 2. genuine results kept

def test_cached_genuine_dragon_fruit_remains_accepted():
    images = [_cached("Fresh Dragon Fruit", relevance=0.88,
                      category="Fruits and Vegetables")]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("dragon fruit")
    )
    assert len(kept) == 1
    assert kept[0]["relevance"] >= 0.70
    assert kept[0]["product_name"] == "Fresh Dragon Fruit"


def test_cached_dragon_fruit_1kg_remains_accepted():
    images = [_cached("Dragon Fruit 1kg Pack", relevance=0.95)]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("dragon fruit 1kg")
    )
    assert len(kept) == 1


# --------------------------------- 3. entries without relevance handled

def test_cached_entry_without_relevance_is_rescored():
    images = [_cached("Tomato", relevance=None,
                      category="Fruits and Vegetables")]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("tomato")
    )
    assert len(kept) == 1
    assert kept[0]["relevance"] >= 0.70


def test_cached_thin_entry_without_metadata_is_a_miss():
    """No product_name -> cannot re-score -> no stored relevance -> miss."""
    images = [{"image_url": "https://example.com/x.jpg", "relevance": None}]
    images = [{k: v for k, v in i.items() if v is not None} for i in images]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("tomato")
    )
    assert kept == []


def test_cached_thin_entry_with_stored_relevance_still_kept():
    """Unscorable entries fall back to stored relevance (backward compat)."""
    images = [{"image_url": "https://example.com/x.jpg", "relevance": 0.90}]
    kept = filter_cached_images(images, limit=5)
    assert len(kept) == 1
    assert kept[0]["relevance"] == 0.90


# ------------------------------------- 4. non-fresh cached searches intact

def test_cached_branded_product_search_still_works():
    images = [
        _cached(
            "Aavin Milk", relevance=0.99,
            source="Open Food Facts", category="Packaged Groceries",
            brand="Aavin", unbranded=False,
            url="https://example.com/aavin.jpg",
        )
    ]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("Aavin Milk")
    )
    assert len(kept) == 1
    assert kept[0]["brand"] == "Aavin"
    assert kept[0]["relevance"] >= 0.70


def test_cached_fresh_produce_single_word_still_works():
    images = [
        _cached("Fresh Tomatoes", relevance=0.96,
                category="Fruits and Vegetables",
                url="https://example.com/t1.jpg"),
        _cached("Tomato Ketchup", relevance=0.90,
                category="Beverages and Snacks",
                url="https://example.com/k.jpg"),
    ]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("tomato")
    )
    # Ketchup is re-scored below threshold by current logic.
    assert [i["image_url"] for i in kept] == ["https://example.com/t1.jpg"]


# --------------------------- 5. order, dedup scope and limits preserved

def test_cached_results_keep_order_and_limit():
    images = [
        _cached(f"Tomato {i}", relevance=0.9 - i * 0.01,
                category="Fruits and Vegetables",
                url=f"https://example.com/t{i}.jpg")
        for i in range(7)
    ]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("tomato")
    )
    assert len(kept) == 5
    assert [i["image_url"] for i in kept] == [
        f"https://example.com/t{i}.jpg" for i in range(5)
    ]


def test_cached_metadata_fields_preserved():
    images = [_cached("Tomato", relevance=0.9,
                      category="Fruits and Vegetables",
                      url="https://example.com/t.jpg")]
    kept = filter_cached_images(
        images, limit=5, query_info=process_query("tomato")
    )
    assert kept[0]["license"] == "test-license"
    assert kept[0]["creator"] == "test-creator"
    assert kept[0]["source"] == "DDGS Images"
