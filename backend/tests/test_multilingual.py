import pytest
from app.services.language_translator import translate_query, is_tamil_script
from app.services.query_processor import process_query, CATEGORY_FRUITS_VEGETABLES, CATEGORY_PACKAGED_GROCERIES, CATEGORY_PERSONAL_CARE


def test_is_tamil_script():
    assert is_tamil_script("தக்காளி") is True
    assert is_tamil_script("ஆப்பிள்") is True
    assert is_tamil_script("thakkali") is False
    assert is_tamil_script("Apple") is False


def test_tamil_script_translation():
    eng, lang, term = translate_query("தக்காளி")
    assert eng == "Tomato"
    assert lang == "tamil"

    eng, lang, term = translate_query("ஆப்பிள்")
    assert eng == "Apple"
    assert lang == "tamil"

    eng, lang, term = translate_query("டாடா உப்பு")
    assert "Tata Salt" in eng or "Salt" in eng
    assert lang == "tamil"


def test_tanglish_translation():
    eng, lang, term = translate_query("thakkali")
    assert eng.lower() == "tomato"
    assert lang == "tanglish"

    eng, lang, term = translate_query("Tata uppu")
    assert "Tata" in eng and "Salt" in eng
    assert lang == "tanglish"

    eng, lang, term = translate_query("vengayam")
    assert eng.lower() == "onion"
    assert lang == "tanglish"

    eng, lang, term = translate_query("Dove soapu")
    assert "Dove" in eng and "Soap" in eng
    assert lang == "tanglish"

    eng, lang, term = translate_query("Colgate pasai")
    assert "Colgate" in eng and "Toothpaste" in eng
    assert lang == "tanglish"


def test_query_processor_with_tanglish_and_tamil():
    # Tanglish Tomato
    q1 = process_query("thakkali")
    assert q1.detected_language == "tanglish"
    assert q1.category == CATEGORY_FRUITS_VEGETABLES
    assert "tomato" in q1.normalized_query

    # Tamil Apple
    q2 = process_query("ஆப்பிள்")
    assert q2.detected_language == "tamil"
    assert q2.category == CATEGORY_FRUITS_VEGETABLES
    assert "apple" in q2.normalized_query

    # Tanglish Tata Salt
    q3 = process_query("Tata uppu")
    assert q3.detected_language == "tanglish"
    assert q3.brand == "Tata"
    assert q3.category == CATEGORY_PACKAGED_GROCERIES
    assert "salt" in q3.normalized_query

    # Tanglish Dove Soap
    q4 = process_query("Dove soapu")
    assert q4.detected_language == "tanglish"
    assert q4.brand == "Dove"
    assert q4.category == CATEGORY_PERSONAL_CARE

    # Tamil Nadu Specific Brands & Tanglish
    q5 = process_query("aavin paal")
    assert q5.brand == "Aavin"
    assert "milk" in q5.normalized_query

    q6 = process_query("idhayam nallennai")
    assert q6.brand == "Idhayam"
    assert "sesame oil" in q6.normalized_query or "oil" in q6.normalized_query

    q7 = process_query("sakthi sambar podi")
    assert q7.brand == "Sakthi"

    q8 = process_query("murungakkai")
    assert q8.category == CATEGORY_FRUITS_VEGETABLES
    assert "drumstick" in q8.normalized_query
