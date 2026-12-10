import pytest
from app.services.query_processor import process_query, CATEGORY_FRUITS_VEGETABLES
from app.services.language_translator import translate_query


@pytest.mark.parametrize(
    "raw_query, expected_intent",
    [
        ("turmeric powder", "generic_product"),
        ("manjal podi", "generic_product"),
        ("மஞ்சள் தூள்", "generic_product"),
        ("fresh turmeric", "generic_product"),
        ("raw turmeric", "generic_product"),
        ("turmeric root", "generic_product"),
        ("turmeric", None),
        ("தக்காளி", "fresh_produce"),
        ("paal", None),
        ("Aavin paal", "packaged_branded_product"),
        ("பார்லே பிஸ்கட்", "packaged_branded_product"),
    ],
)
def test_turmeric_and_produce_intent(raw_query, expected_intent):
    q = process_query(raw_query)
    if expected_intent is None:
        assert q.intent not in ("fresh_produce", "packaged_branded_product")
        return

    assert q.intent == expected_intent, raw_query
    if raw_query in ("turmeric powder", "manjal podi", "மஞ்சள் தூ׳ல்", "மஞ்சள் தூள்"):
        assert q.category != CATEGORY_FRUITS_VEGETABLES or q.is_fresh_produce is False


def test_turmeric_translation_preserved():
    en, lang, term = translate_query("மஞ்சள் தூள்")
    assert "turmeric" in en.lower()
    assert lang == "tamil"


def test_fact_provider_fallback_is_available():
    from app.services.image_search_manager import ImageSearchManager
    m = ImageSearchManager()
    q = process_query("Aavin paal")
    provs = m.get_providers_for_category(q, unbranded_only=False)
    names = [p.name for p in provs]
    assert "DDGS Images" in names
    assert "Open Food Facts" in names
    assert "Tavily Images" in names
    assert "Wikimedia Commons" not in names