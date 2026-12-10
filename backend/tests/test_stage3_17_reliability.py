"""Stage 3.17 regression tests: numeric variant tokens are product identity.

Confirms the lactogen-1 fix: pure-digit product terms (stage/variant numbers)
must count as product evidence instead of being dropped by the len>1 filter.
Offline only - no provider or network calls.
"""

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import process_query


def _rel(title, query="lactogen 1", **kw):
    qi = process_query(query)
    result = {"product_name": title, "brand": kw.get("brand"), "source": "DDGS Images"}
    return calculate_relevance(result, qi)


def test_lactogen_1_stage_titles_are_exact_product():
    for title in (
        "Nestle Lactogen 1 900g | Smart Price Specials",
        "Lactogen 1 Starter Infant Formula Gentle Nutrition",
        "Buy Lactogen Pro 1 Powder, 1.2 kg Pack",
    ):
        score, mt = _rel(title)
        assert score >= 0.70, (title, score, mt)
        assert mt == "exact_product", (title, mt)


def test_wrong_stage_number_rejected():
    # "lactogen 2" must not match stage-1 titles.
    score, mt = _rel("Nestle Lactogen 1 900g Infant Formula", query="lactogen 2")
    assert score < 0.70


def test_lactogen_bare_brand_query_not_exact():
    # Brand-only query never claims exact_product.
    qi = process_query("lactogen")
    score, mt = calculate_relevance(
        {"product_name": "Nestle Lactogen 1 900g", "source": "DDGS Images"}, qi)
    assert mt != "exact_product"


def test_alpha_product_terms_unchanged():
    # Non-numeric behavior preserved: sesame/gingelly synonym still works.
    qi = process_query("Patanjali Sesame Oil")
    score, mt = calculate_relevance(
        {"product_name": "Patanjali Gingelly Oil 1L", "brand": "Patanjali",
         "source": "DDGS Images"}, qi)
    assert mt == "exact_product"
