"""Stage 3.3.1 — D1: English queries must not be misclassified as Tanglish.

Root cause fixed in ``app.services.language_translator``: the Tanglish brand key
"aavin" was matched directly in the query text, so "Aavin Milk" and "Aavin"
were reported as ``detected_language="tanglish"``. Latin-script brand names are
now excluded from the Tanglish *detection* pass while the translation still uses
the full text, so "aavin paal" stays Tanglish through the product word "paal".
"""

import pytest

from app.services.language_translator import translate_query
from app.services.query_processor import (
    process_query,
    CATEGORY_PACKAGED_GROCERIES,
    CATEGORY_PERSONAL_CARE,
    CATEGORY_BEVERAGES_SNACKS,
)


# (query, expected detected_language)
# "Aavin பால்" keeps the existing documented classification: the translator has
# no separate "mixed" label, and Tamil-script input is classified as "tamil".
LANGUAGE_TABLE = [
    ("Aavin Milk", "english"),
    ("Aavin", "english"),
    ("Parle-G Biscuits", "english"),
    ("Tata Salt", "english"),
    ("Colgate Toothpaste", "english"),
    ("Tomato", "english"),
    ("Milk", "english"),
    ("thakkali", "tanglish"),
    ("paal", "tanglish"),
    ("nallennai", "tanglish"),
    ("takkali", "tanglish"),
    ("தக்காளி", "tamil"),
    ("பால்", "tamil"),
    ("நல்லெண்ணெய்", "tamil"),
    ("Aavin பால்", "tamil"),
]


@pytest.mark.parametrize("query, expected_language", LANGUAGE_TABLE)
def test_translate_query_language_table(query, expected_language):
    """translate_query() classifies each query in the Stage 3.3.1 language table."""
    _english, detected_language, _term = translate_query(query)
    assert detected_language == expected_language, (query, detected_language)


@pytest.mark.parametrize("query, expected_language", LANGUAGE_TABLE)
def test_process_query_language_table(query, expected_language):
    """process_query() surfaces the same classification to the API layer."""
    assert process_query(query).detected_language == expected_language, query


# ------------------------------------------------------- D1 defect regressions

def test_aavin_milk_is_english_not_tanglish():
    """Explicit D1 defect: "Aavin Milk" was reported as tanglish."""
    _english, detected_language, _term = translate_query("Aavin Milk")
    assert detected_language == "english"


def test_aavin_brand_only_is_english():
    """Explicit D1 defect: bare "Aavin" was reported as tanglish."""
    _english, detected_language, _term = translate_query("Aavin")
    assert detected_language == "english"


def test_aavin_query_translation_is_unchanged():
    """The English text handed to providers must not change for "Aavin Milk"."""
    english, detected_language, _term = translate_query("Aavin Milk")
    assert detected_language == "english"
    assert english.strip().lower() == "aavin milk"


# ------------------------------------- Tanglish still detected via product words

def test_aavin_paal_stays_tanglish():
    """A genuine Tanglish product word must still classify the query as tanglish."""
    english, detected_language, term = translate_query("aavin paal")
    assert detected_language == "tanglish"
    assert "milk" in english.lower()
    assert term == "paal"


def test_aavin_nei_stays_tanglish():
    english, detected_language, _term = translate_query("aavin nei")
    assert detected_language == "tanglish"
    assert "ghee" in english.lower()


@pytest.mark.parametrize("query", ["sakthi", "takkali", "paal", "nallennai"])
def test_other_tanglish_brands_and_words_unchanged(query):
    _english, detected_language, _term = translate_query(query)
    assert detected_language == "tanglish"


# -------------------------------------- brand & category detection are unchanged

def test_aavin_milk_brand_and_category_unchanged():
    q = process_query("Aavin Milk")
    assert q.detected_language == "english"
    assert q.brand == "Aavin"
    assert q.category == CATEGORY_PACKAGED_GROCERIES
    assert "milk" in q.normalized_query


def test_tata_salt_brand_and_category_unchanged():
    q = process_query("Tata Salt")
    assert q.detected_language == "english"
    assert q.brand == "Tata"
    assert q.category == CATEGORY_PACKAGED_GROCERIES


def test_colgate_toothpaste_brand_and_category_unchanged():
    q = process_query("Colgate Toothpaste")
    assert q.detected_language == "english"
    assert q.brand == "Colgate"
    assert q.category == CATEGORY_PERSONAL_CARE


def test_parle_g_biscuits_brand_and_category_unchanged():
    q = process_query("Parle-G Biscuits")
    assert q.detected_language == "english"
    assert q.brand == "Parle"
    assert q.category == CATEGORY_BEVERAGES_SNACKS


def test_aavin_paal_brand_still_detected():
    q = process_query("aavin paal")
    assert q.detected_language == "tanglish"
    assert q.brand == "Aavin"
    assert "milk" in q.normalized_query
