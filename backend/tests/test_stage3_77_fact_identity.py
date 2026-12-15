"""Stage 3.77 — Fact providers as identity/query-enrichment and photo demotion tests."""
from app.services.fact_identity import (
    extract_fact_identity_hints,
    fact_demote_photos_enabled,
)
from app.services.image_ranker import calculate_relevance, rank_and_filter_results
from app.services.query_processor import process_query


def test_fact_demotion_disabled_by_default(monkeypatch):
    monkeypatch.delenv("FACT_DEMOTE_PHOTOS_ENABLED", raising=False)
    assert fact_demote_photos_enabled() is False


def test_extract_fact_identity_hints_barcode_size_and_enriched_query():
    qi = process_query("Britannia NutriChoice Biscuit")
    fact_hits = [
        {
            "product_name": "NutriChoice Digestive Biscuit 100g",
            "brand": "Britannia",
            "source": "Open Food Facts",
            "source_url": "https://world.openfoodfacts.org/product/8901063092105/nutrichoice",
            "image_url": "https://images.openfoodfacts.org/x.jpg",
        }
    ]
    hints = extract_fact_identity_hints(fact_hits, qi)
    assert hints["brand"] == "Britannia"
    assert hints["barcode"] == "8901063092105"
    assert hints["size"] == "100g"
    assert "100g" in hints["enriched_query"]


def test_fact_photos_demoted_when_enabled(monkeypatch):
    monkeypatch.setenv("FACT_DEMOTE_PHOTOS_ENABLED", "true")
    qi = process_query("Aachi Chilli Powder")
    raw = [
        {
            "product_name": "Aachi Chilli Powder 100g",
            "brand": "Aachi",
            "category": "Packaged Groceries",
            "image_url": "https://images.openfoodfacts.org/aachi.jpg",
            "source": "Open Food Facts",
        },
        {
            "product_name": "Aachi Chilli Powder 100g",
            "brand": "Aachi",
            "category": "Packaged Groceries",
            "image_url": "https://www.bigbasket.com/media/aachi.jpg",
            "source": "Brand Site",
        },
    ]
    ranked = rank_and_filter_results(raw, qi, limit=5)
    assert [r.source for r in ranked] == ["Brand Site", "Open Food Facts"]


def test_wrong_variant_pears_and_nutrichoice_not_exact_product():
    qi_pears = process_query("Pears Blue Soap")
    rel, mt = calculate_relevance(
        {"product_name": "Pears Pure & Gentle Amber Soap", "brand": "Pears", "image_url": "https://x.com/1.jpg"},
        qi_pears,
    )
    assert mt != "exact_product" and rel < 0.70

    qi_nc = process_query("Britannia NutriChoice Biscuit")
    rel2, mt2 = calculate_relevance(
        {"product_name": "Sunfeast Ragi Cookies", "brand": "Sunfeast", "image_url": "https://x.com/2.jpg"},
        qi_nc,
    )
    assert mt2 != "exact_product" and rel2 < 0.70
