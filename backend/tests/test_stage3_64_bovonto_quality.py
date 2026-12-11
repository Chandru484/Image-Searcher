"""Stage 3.64 — Bovonto Render regression: package-size protection,
editorial/page-type classification, brand metadata consistency and
cache re-score correctness.

Confirmed Render defects fixed here:
- "Packaging Size: 300" (unitless declared size) scored 1.0 exact_product
  for a 600ml query.
- Brand+product titles without size evidence claimed exact_product.
- News/portfolio pages were indistinguishable from product listings.
- is_unbranded=true / brand=null on results whose titles evidence the brand.
- Cached entries kept stale match_type after rules tightened.
"""

import pytest

from app.database.mongodb import filter_cached_images
from app.services.image_assessment import (
    PAGE_TYPE_DESIGN_PORTFOLIO,
    PAGE_TYPE_EDITORIAL,
    PAGE_TYPE_PRODUCT_LISTING,
    assess_result,
    classify_page_type,
)
from app.services.image_ranker import (
    brand_evidence_brand,
    calculate_relevance,
    rank_and_filter_results,
)
from app.services.query_processor import process_query
from app.thresholds import is_relevant_score


def _item(name, brand=None, category="General", source="DDGS Images",
          source_url=None, **kw):
    it = {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        **kw,
    }
    if source_url:
        it["source_url"] = source_url
    return it


def _score(query, item):
    return calculate_relevance(item, process_query(query))


# ------------------------------------------------- Phase B: package size

def test_declared_300ml_conflicts_with_600ml_query():
    """The exact Render result: 'Packaging Size: 300' vs 'Kalimark Bovonto 600ml'."""
    rel, match_type = _score(
        "Kalimark Bovonto 600ml",
        _item("Black Cola Kalimark Bovonto Cold Drinks, Packaging Size: 300"),
    )
    assert rel <= 0.30
    assert match_type == "generic_keyword"
    assert not is_relevant_score(rel)


def test_declared_300ml_conflicts_with_bovonto_600ml():
    rel, _ = _score(
        "Bovonto 600ml",
        _item("Black Cola Kalimark Bovonto Cold Drinks, Packaging Size: 300"),
    )
    assert not is_relevant_score(rel)


@pytest.mark.parametrize("declared,query", [
    ("Packaging Size: 300", "Kalimark Bovonto 600ml"),
    ("Packaging Size: 750", "Kalimark Bovonto 600ml"),
    ("Pack Size: 500", "Kalimark Bovonto 600ml"),
    ("Size: 250", "Bovonto 600ml"),
])
def test_unitless_declared_sizes_conflict(declared, query):
    rel, _ = _score(query, _item(f"Kalimark Bovonto Cold Drinks, {declared}"))
    assert not is_relevant_score(rel)


def test_unitless_declared_size_matching_query_is_neutral():
    """'Size: 600' against a 600ml query is weak but non-conflicting evidence."""
    rel, _ = _score(
        "Kalimark Bovonto 600ml",
        _item("Kalimark Bovonto Cold Drinks, Packaging Size: 600"),
    )
    assert is_relevant_score(rel)


def test_unitful_750ml_still_conflicts():
    rel, _ = _score("Bovonto 600ml", _item("Kalimark Bovonto 750ml"))
    assert not is_relevant_score(rel)


def test_missing_size_evidence_caps_at_same_brand():
    """Brand+product title without any size evidence must not claim exact_product."""
    rel, match_type = _score(
        "Kalimark Bovonto 600ml",
        _item("Kalimark Bovonto Cold Drink"),
    )
    assert is_relevant_score(rel)
    assert match_type == "same_brand"


def test_confirmed_size_keeps_exact_product():
    rel, match_type = _score(
        "Kalimark Bovonto 600ml",
        _item("Bovonto Cola Soft Drink 600ml", brand="Kalimark"),
    )
    assert match_type == "exact_product"
    assert rel >= 0.95


# ------------------------------------------- Phase C: page-type honesty

def test_news_article_classified_editorial():
    page = classify_page_type(_item(
        "Bovonto-Fame Kalimark Broadens Portfolio with Juices and Dal Products",
        source_url="https://www.foodinfotech.com/bovonto-fame-kalimark-broadens-portfolio-with-juices-and-dal-products",
    ))
    assert page["page_type"] == PAGE_TYPE_EDITORIAL


def test_packaging_design_portfolio_classified():
    page = classify_page_type(_item(
        "Kalimark bovonto 26/09/2022 | Regin.in",
        source_url="https://www.regin.in/packaging-designs/kalimark-bovonto-26092022",
    ))
    assert page["page_type"] == PAGE_TYPE_DESIGN_PORTFOLIO


def test_indiamart_listing_classified_product_listing():
    page = classify_page_type(_item(
        "Black Cola Kalimark Bovonto Cold Drinks",
        source_url="https://www.indiamart.com/proddetail/kalimark-bovonto-24090797248.html",
    ))
    assert page["page_type"] == PAGE_TYPE_PRODUCT_LISTING


def test_editorial_page_lowers_presentation_score():
    editorial = assess_result(_item(
        "Bovonto-Fame Kalimark Broadens Portfolio",
        source_url="https://www.tribuneindia.com/news/business/bovonto-fame-kalimark",
    ))
    listing = assess_result(_item(
        "Kalimark Bovonto Cold Drinks 600ml",
        source_url="https://www.indiamart.com/proddetail/x-123.html",
    ))
    assert "editorial_page" in editorial["presentation_flags"]
    assert editorial["page_type"] == PAGE_TYPE_EDITORIAL
    assert editorial["presentation_score"] < listing["presentation_score"]


def test_editorial_identity_still_same_brand_not_exact():
    """News titles evidence brand+product but no sellable packshot claim."""
    rel, match_type = _score(
        "Kalimark Bovonto 600ml",
        _item(
            "Bovonto-Fame Kalimark Broadens Portfolio with Juices and Dal Products",
            source_url="https://www.tribuneindia.com/news/business/bovonto-fame-kalimark",
        ),
    )
    assert match_type == "same_brand"
    assert rel < 0.95


# ------------------------------------------------- Phase D: brand metadata

def test_brand_metadata_restored_from_title_evidence():
    """DDGS item with brand=None whose title says Bovonto is NOT unbranded."""
    qi = process_query("Bovonto 600ml")
    item = _item("Kalimark Bovonto 600ml Health Drink")  # no brand field
    results = rank_and_filter_results([item], qi, limit=5)
    assert len(results) == 1
    r = results[0]
    assert r.is_unbranded is False
    assert r.brand == "Bovonto"


def test_brand_evidence_helper_matches_query_brand():
    qi = process_query("Kalimark Bovonto 600ml")
    assert brand_evidence_brand(
        _item("Kalimark bovonto 26/09/2022 | Regin.in"), qi
    ) == "Kalimark"
    # Title without the queried brand -> no evidence -> stays unbranded.
    assert brand_evidence_brand(_item("Bovonto Cold Drink"), qi) is None


def test_unbranded_produce_stays_unbranded():
    qi = process_query("tomato")
    results = rank_and_filter_results(
        [_item("Fresh Tomatoes", category="Fruits and Vegetables")], qi, limit=5
    )
    assert results and results[0].is_unbranded is True
    assert results[0].brand is None


# ------------------------------------------------- Phase E: cache re-score

def test_cache_read_drops_size_conflict_and_updates_match_type():
    """Cached docs re-score under current rules: the 300ml entry is dropped,
    the missing-size entry keeps same_brand (not stale exact_product)."""
    qi = process_query("Kalimark Bovonto 600ml")
    cached = [
        _item("Black Cola Kalimark Bovonto Cold Drinks, Packaging Size: 300",
              relevance=1.0, match_type="exact_product"),
        _item("Kalimark Bovonto Cold Drink",
              relevance=1.0, match_type="exact_product"),
        _item("Bovonto Cola Soft Drink 600ml", brand="Kalimark",
              relevance=1.0, match_type="exact_product"),
    ]
    kept = filter_cached_images(cached, limit=5, query_info=qi)
    names = [k["product_name"] for k in kept]
    assert not any("Packaging Size: 300" in n for n in names)
    by_name = {k["product_name"]: k for k in kept}
    assert by_name["Kalimark Bovonto Cold Drink"]["match_type"] == "same_brand"
    assert by_name["Bovonto Cola Soft Drink 600ml"]["match_type"] == "exact_product"


def test_cache_read_backfills_brand_metadata():
    qi = process_query("Bovonto 600ml")
    cached = [_item(
        "Kalimark Bovonto 600ml Health Drink",
        relevance=0.84, match_type="same_brand",
        is_unbranded=True, brand=None,
    )]
    kept = filter_cached_images(cached, limit=5, query_info=qi)
    assert len(kept) == 1
    assert kept[0]["is_unbranded"] is False
    assert kept[0]["brand"] == "Bovonto"


# ------------------------------------------- original bicycle-bottle guard

def test_bicycle_bottle_regression_still_rejected():
    rel, _ = _score(
        "Bovonto 600ml",
        _item("BOTOL MINUM SEPEDA PRO 600ML BIDON BLACK"),
    )
    assert not is_relevant_score(rel)


def test_genuine_bovonto_accepted_same_brand():
    rel, match_type = _score(
        "Bovonto 600ml",
        _item("Kalimark Bovonto 600ml Health Drink"),
    )
    assert is_relevant_score(rel)
    assert match_type == "same_brand"
