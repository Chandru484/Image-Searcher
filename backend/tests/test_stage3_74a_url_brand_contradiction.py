"""Stage 3.74a — contradictory brand evidence in image/page URLs.

Regression contract: a matching title must never override contradictory
image evidence. The Lifebuoy/Medimix case: a DDGS result whose title says
"Lifebuoy" but whose source or image URL belongs to Medimix is not a
Lifebuoy product and must be rejected regardless of title wording.
"""

import pytest

from app.services.image_ranker import calculate_relevance, rank_and_filter_results
from app.services.query_processor import process_query
from app.thresholds import is_relevant_score

LIFEBUOY_TITLE = "Lifebuoy Total 10 Soap with Neem & Lemongrass 125g"
MEDIMIX_PAGE = "https://www.medimixayurveda.com/products/medimix-ayurvedic-soap"
MEDIMIX_IMAGE = "https://cdn.medimixayurveda.com/media/medimix-soap-125g.jpg"
LIFEBUOY_PAGE = "https://www.lifebuoy.com/in/products/total-soap"
LIFEBUOY_IMAGE = "https://images.lifebuoy.com/total-soap-125g-packshot.jpg"


def _score(query, item_overrides):
    q = process_query(query)
    item = {
        "product_name": LIFEBUOY_TITLE,
        "brand": "Lifebuoy",
        "category": "Personal Care",
        "image_url": LIFEBUOY_IMAGE,
        "source_url": LIFEBUOY_PAGE,
        "source": "DDGS Images",
        "is_unbranded": False,
    }
    item.update(item_overrides)
    return calculate_relevance(item, q)


# ------------------------------------------------- mandatory regression case

def test_lifebuoy_title_on_medimix_page_is_rejected():
    score, _ = _score(
        "lifebuoy soap",
        {"source_url": MEDIMIX_PAGE, "image_url": MEDIMIX_IMAGE},
    )
    assert not is_relevant_score(score), f"Medimix-hosted Lifebuoy title scored {score}"


def test_lifebuoy_title_with_medimix_in_image_url_only_is_rejected():
    score, _ = _score("lifebuoy soap", {"image_url": MEDIMIX_IMAGE})
    assert not is_relevant_score(score), f"Medimix image URL scored {score}"


def test_lifebuoy_title_with_medimix_in_source_url_only_is_rejected():
    score, _ = _score("lifebuoy soap", {"source_url": MEDIMIX_PAGE})
    assert not is_relevant_score(score), f"Medimix page URL scored {score}"


def test_genuine_lifebuoy_packshot_still_accepted():
    score, match_type = _score("lifebuoy soap", {})
    assert is_relevant_score(score), f"genuine Lifebuoy scored {score}"
    assert match_type == "exact_product"


def test_ambiguous_brand_key_in_url_does_not_veto():
    # "vim"/"hit" style common-word keys are too ambiguous to serve as
    # URL contradiction evidence — an unrelated page URL must not veto.
    score, _ = _score(
        "lifebuoy soap",
        {"source_url": "https://vim.org/doc/vim_user_01.html",
         "image_url": "https://vim.org/images/logo.png"},
    )
    assert is_relevant_score(score), f"ambiguous URL key vetoed Lifebuoy at {score}"


def test_contradiction_applies_to_other_brands():
    q = process_query("pears blue soap")
    item = {
        "product_name": "Pears Blue Soap with Glycerine 125g",
        "brand": "Pears",
        "category": "Personal Care",
        "image_url": MEDIMIX_IMAGE,
        "source_url": MEDIMIX_PAGE,
        "source": "DDGS Images",
        "is_unbranded": False,
    }
    score, _ = calculate_relevance(item, q)
    assert not is_relevant_score(score), f"Medimix-hosted Pears title scored {score}"


def test_ranker_drops_medimix_url_result_end_to_end():
    q = process_query("lifebuoy soap")
    results = [
        {
            "product_name": LIFEBUOY_TITLE,
            "brand": "Lifebuoy",
            "category": "Personal Care",
            "image_url": MEDIMIX_IMAGE,
            "source_url": MEDIMIX_PAGE,
            "source": "DDGS Images",
            "is_unbranded": False,
        },
        {
            "product_name": LIFEBUOY_TITLE,
            "brand": "Lifebuoy",
            "category": "Personal Care",
            "image_url": LIFEBUOY_IMAGE,
            "source_url": LIFEBUOY_PAGE,
            "source": "DDGS Images",
            "is_unbranded": False,
        },
    ]
    ranked = rank_and_filter_results(results, q, limit=5)
    assert [r.image_url for r in ranked] == [LIFEBUOY_IMAGE]
