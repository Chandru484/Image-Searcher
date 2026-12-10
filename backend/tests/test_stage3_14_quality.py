"""Stage 3.14 regression tests: TN retail pulse/cereal mappings and
baby/frozen brand catalog additions confirmed by the live 25-query eval.

Covers only offline query processing - no provider or network calls.
"""

from app.services.query_processor import (
    CATEGORY_BABY_CARE,
    CATEGORY_FROZEN_RTE,
    CATEGORY_PACKAGED_GROCERIES,
    process_query,
)


def _pq(q):
    return process_query(q, requested_category="all", unbranded=False)


# --- Tamil/Tanglish pulses & cereals -----------------------------------------

def test_tanglish_sundal_translates_to_sundal_not_chickpeas():
    qi = _pq("sundal")
    assert qi.detected_language == "tanglish"
    assert qi.translated_query == "Sundal"
    assert qi.category == CATEGORY_PACKAGED_GROCERIES


def test_tamil_sundal_translates():
    qi = _pq("சுண்டல்")
    assert qi.translated_query == "Sundal"
    assert qi.category == CATEGORY_PACKAGED_GROCERIES


def test_tanglish_ulundhu_ulundu_map_to_urad_dal():
    for q in ("ulundhu", "ulundu"):
        qi = _pq(q)
        assert qi.translated_query == "Urad Dal", q
        assert qi.category == CATEGORY_PACKAGED_GROCERIES


def test_tamil_ulundhu_maps_to_urad_dal():
    qi = _pq("உளுந்து")
    assert qi.translated_query == "Urad Dal"
    assert qi.category == CATEGORY_PACKAGED_GROCERIES


def test_tanglish_pulse_aliases():
    assert _pq("paruppu").translated_query == "Dal"
    assert _pq("thuvaram").translated_query == "Toor Dal"
    assert _pq("kadalai paruppu").translated_query == "Chana Dal"
    assert _pq("ulutham paruppu").translated_query == "Urad Dal"


def test_dal_queries_classify_packaged_groceries():
    for q in ("thuvaram paruppu", "ulundhu", "sundal", "paruppu"):
        assert _pq(q).category == CATEGORY_PACKAGED_GROCERIES, q


# --- Baby Care brands (live-eval confirmed gaps) ------------------------------

def test_mamy_poko_brand_and_category():
    qi = _pq("mamy poko pants")
    assert qi.brand == "MamyPoko"
    assert qi.category == CATEGORY_BABY_CARE


def test_mamy_poko_bare_is_baby_care():
    # "mamy poko" doubles as a Baby Care category keyword, so the query carries
    # product evidence and is not brand-only - but it must still classify.
    qi = _pq("mamy poko")
    assert qi.brand == "MamyPoko"
    assert qi.category == CATEGORY_BABY_CARE


def test_baby_diaper_brands():
    for q, brand in (("pampers diapers", "Pampers"),
                     ("huggies", "Huggies"),
                     ("molfix", "Molfix")):
        qi = _pq(q)
        assert qi.brand == brand, q
        assert qi.category == CATEGORY_BABY_CARE, q


def test_johnson_baby_shampoo():
    qi = _pq("johnson baby shampoo")
    assert qi.brand == "Johnson"
    assert qi.category == CATEGORY_BABY_CARE


# --- Frozen/RTE brands ---------------------------------------------------------

def test_frozen_brands_route_to_frozen_rte():
    cases = [
        ("safal frozen peas", "Safal"),
        ("mccain french fries", "McCain"),
        ("mtr ready to eat", "MTR"),
    ]
    for q, brand in cases:
        qi = _pq(q)
        assert qi.brand == brand, q
        assert qi.category == CATEGORY_FROZEN_RTE, q
        assert qi.is_fresh_produce is False, q


def test_frozen_peas_still_not_fresh_produce():
    qi = _pq("frozen peas")
    assert qi.category == CATEGORY_FROZEN_RTE
    assert qi.is_fresh_produce is False


# --- Preserved behaviour --------------------------------------------------------

def test_english_sundal_does_not_leak_brand_or_fresh():
    qi = _pq("sundal")
    assert qi.brand is None
    assert qi.is_fresh_produce is False


def test_plain_dal_still_groceries():
    assert _pq("toor dal").category == CATEGORY_PACKAGED_GROCERIES
    assert _pq("urad dal").category == CATEGORY_PACKAGED_GROCERIES


# --- Live-eval confirmed fixes: formula brands, partial translations, sizes ---

def test_formula_brands_route_baby_care():
    for q, brand in (("cerelac", "Nestle"), ("nan pro", "Nestle"),
                     ("lactogen 1", "Lactogen")):
        qi = _pq(q)
        assert qi.brand == brand, q
        assert qi.category == CATEGORY_BABY_CARE, q


def test_baby_evidence_beats_personal_care_brand_default():
    qi = _pq("himalaya baby soap")
    assert qi.brand == "Himalaya"
    assert qi.category == CATEGORY_BABY_CARE
    # Bare personal-care query unchanged
    assert _pq("himalaya soap").category != CATEGORY_BABY_CARE


def test_green_peas_translations_have_no_residue():
    for q in ("பச்சை பட்டாணி", "pachai pattani"):
        qi = _pq(q)
        assert qi.translated_query == "Green Peas", q
        assert qi.category == "Fruits and Vegetables", q
        assert qi.is_fresh_produce is True, q


def test_frozen_peas_tamil_translation():
    qi = _pq("உறைந்த பட்டாணி")
    assert qi.translated_query == "Frozen Green Peas"
    assert qi.category == CATEGORY_FROZEN_RTE
    assert qi.is_fresh_produce is False


def test_size_token_restores_ambiguous_brand():
    qi = _pq("boost 500g")
    assert qi.brand == "Boost"
    assert qi.category == "Beverages and Snacks"
    # Bare ambiguous word still suppressed
    assert _pq("boost").brand is None
    assert _pq("hit").brand is None
