import pytest
from app.services.query_processor import (
    process_query,
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_FRUITS_VEGETABLES,
    CATEGORY_PERSONAL_CARE,
    CATEGORY_HOUSEHOLD_PRODUCTS,
    CATEGORY_BEVERAGES_SNACKS,
)


def test_tata_salt_query():
    info = process_query("Tata Salt")
    assert info.brand == "Tata"
    assert info.category == CATEGORY_PACKAGED_GROCERIES
    assert "salt" in info.cleaned_terms.lower()
    assert info.is_fresh_produce is False


def test_aashirvaad_atta_query():
    info = process_query("Aashirvaad Atta")
    assert info.brand == "Aashirvaad"
    assert info.category == CATEGORY_PACKAGED_GROCERIES
    assert "atta" in info.cleaned_terms.lower()


def test_parle_g_query():
    info = process_query("Parle-G")
    assert info.brand == "Parle"
    assert info.category == CATEGORY_BEVERAGES_SNACKS


def test_dove_soap_query():
    info = process_query("Dove Soap")
    assert info.brand == "Dove"
    assert info.category == CATEGORY_PERSONAL_CARE
    assert "soap" in info.cleaned_terms.lower()


def test_colgate_query():
    info = process_query("Colgate")
    assert info.brand == "Colgate"
    assert info.category == CATEGORY_PERSONAL_CARE


def test_surf_excel_query():
    info = process_query("Surf Excel")
    assert info.brand == "Surf Excel"
    assert info.category == CATEGORY_HOUSEHOLD_PRODUCTS


def test_pepsi_query():
    info = process_query("Pepsi")
    assert info.brand == "Pepsi"
    assert info.category == CATEGORY_BEVERAGES_SNACKS


def test_fresh_produce_queries():
    for item in ["Apple", "Tomato", "Banana", "Potato", "Onion"]:
        info = process_query(item)
        assert info.is_fresh_produce is True
        assert info.category == CATEGORY_FRUITS_VEGETABLES
        assert info.brand is None


def test_empty_query():
    info = process_query("   ")
    assert info.normalized_query == ""
    assert info.brand is None


def test_requested_category_override():
    info = process_query("Apple", requested_category="packaged_groceries")
    assert info.category == CATEGORY_PACKAGED_GROCERIES
