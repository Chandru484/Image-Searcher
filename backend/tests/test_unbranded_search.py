import pytest
from app.services.query_processor import process_query
from app.services.image_ranker import calculate_relevance, rank_and_filter_results


def test_unbranded_query_processing():
    # When user searches generic item with unbranded=True
    query_info = process_query("Soap", unbranded=True)
    assert query_info.unbranded_only is True
    assert query_info.brand is None
    assert query_info.is_generic_query is True

    # When user searches a brand name with unbranded=True, brand is stripped to find commodity
    branded_query = process_query("Dove Soap", unbranded=True)
    assert branded_query.unbranded_only is True
    assert branded_query.brand is None
    assert "soap" in branded_query.cleaned_terms.lower()


def test_unbranded_prioritization_over_branded_packaging_for_generic_query():
    # For a generic query "Soap" where brand is not mentioned
    query_info = process_query("Soap")
    assert query_info.brand is None

    unbranded_soap = {
        "product_name": "Bar of handmade soap",
        "brand": None,
        "category": "Personal Care",
        "image_url": "https://upload.wikimedia.org/soap.jpg",
        "source": "Wikimedia Commons",
        "is_unbranded": True,
    }

    branded_soap = {
        "product_name": "Dove Beauty Cream Bar",
        "brand": "Dove",
        "category": "Personal Care",
        "image_url": "https://world.openbeautyfacts.org/dove.jpg",
        "source": "Open Beauty Facts",
        "is_unbranded": False,
    }

    score_unbranded, match_unbranded = calculate_relevance(unbranded_soap, query_info)
    score_branded, match_branded = calculate_relevance(branded_soap, query_info)

    # Unbranded photograph must score higher than third-party branded packaging when user asked for "Soap"
    assert score_unbranded >= 0.90
    assert score_unbranded > score_branded

    # And in ranking, unbranded is first
    ranked = rank_and_filter_results([branded_soap, unbranded_soap], query_info, limit=5)
    assert len(ranked) == 2
    assert ranked[0].is_unbranded is True
    assert ranked[0].product_name == "Bar of handmade soap"


def test_unbranded_only_excludes_branded_packaging():
    query_info = process_query("Salt", unbranded=True)

    unbranded_salt = {
        "product_name": "Table salt shaker and crystals",
        "brand": None,
        "category": "Packaged Groceries",
        "image_url": "https://upload.wikimedia.org/salt.jpg",
        "source": "Wikimedia Commons",
        "is_unbranded": True,
    }

    branded_salt = {
        "product_name": "Tata Salt Vacuum Evaporated",
        "brand": "Tata",
        "category": "Packaged Groceries",
        "image_url": "https://world.openfoodfacts.org/tatasalt.jpg",
        "source": "Open Food Facts",
        "is_unbranded": False,
    }

    ranked = rank_and_filter_results([branded_salt, unbranded_salt], query_info, limit=5)
    # The branded package should be completely excluded
    assert len(ranked) == 1
    assert ranked[0].product_name == "Table salt shaker and crystals"
    assert ranked[0].is_unbranded is True
    assert ranked[0].brand is None
