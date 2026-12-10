"""Stage 3.19 regression tests: identity_phrase must not bypass conflicting
product variant terms (numeric and alpha variants).

Offline only - deterministic fixtures, no provider or network calls.
"""

from app.services.image_ranker import calculate_relevance
from app.services.query_processor import process_query


def _rel(query, title, brand=None):
    qi = process_query(query)
    return calculate_relevance(
        {"product_name": title, "brand": brand, "source": "DDGS Images"}, qi)


# --- Conflicting variants rejected -------------------------------------------

def test_nan_pro_stage_conflict_rejected():
    score, mt = _rel("nan pro 2", "Nestle Nan Pro 1 Infant Formula 400g")
    assert score < 0.70


def test_cerelac_stage_conflict_rejected():
    score, mt = _rel("cerelac 2", "Cerelac 1 Infant Cereal 300g")
    assert score < 0.70


def test_kitkat_variant_conflict_rejected():
    score, mt = _rel("kit kat 2 finger", "Kit Kat Chunky Chocolate")
    assert score < 0.70


def test_lactogen_stage_conflict_still_rejected():
    score, mt = _rel("lactogen 2", "Nestle Lactogen 1 900g")
    assert score < 0.70


# --- Correct matches preserved -------------------------------------------------

def test_matching_variants_accepted():
    for q, t in (
        ("nan pro 1", "Nestle Nan Pro 1 Infant Formula 400g"),
        ("nan pro 2", "Nestle Nan Pro 2 Infant Formula 400g"),
        ("cerelac 1", "Cerelac 1 Infant Cereal 300g"),
        ("kit kat 2 finger", "Kit Kat 2 Finger Chocolate"),
        ("lactogen 1", "Nestle Lactogen 1 900g"),
        ("amul milk 500ml", "Amul Taaza Milk 500ml Packet"),
    ):
        score, mt = _rel(q, t)
        assert score >= 0.70 and mt == "exact_product", (q, t, score, mt)


def test_wrong_size_still_rejected():
    score, mt = _rel("amul milk 500ml", "Amul Taaza Milk 1L Packet")
    assert score < 0.70


# --- Bare queries and synonyms preserved ---------------------------------------

def test_bare_product_line_queries_unchanged():
    for q, t in (("nan pro", "Nestle Nan Pro 1 Infant Formula"),
                 ("kit kat", "Kit Kat Chunky Chocolate"),
                 ("lactogen", "Nestle Lactogen 1 900g")):
        score, mt = _rel(q, t)
        assert score >= 0.70, (q, score, mt)
        assert mt != "exact_product" or q != "lactogen", (q, mt)


def test_parle_g_biscuits_identity_preserved():
    # No digit variant -> identity_phrase path unchanged.
    score, mt = _rel("parle-g biscuits", "Parle-G Glucose Biscuits")
    assert score >= 0.70


def test_sesame_gingelly_synonym_intact():
    score, mt = _rel("Patanjali Sesame Oil", "Patanjali Gingelly Oil 1L",
                     brand="Patanjali")
    assert mt == "exact_product"
