"""Stage 3.62B — provenance, presentation and usage-rights classification."""

from app.services.image_assessment import (
    PROVENANCE_ESTABLISHED_RETAILER,
    PROVENANCE_MANUFACTURER,
    PROVENANCE_OTHER_WEB,
    PROVENANCE_UNKNOWN,
    RIGHTS_CONDITIONAL,
    RIGHTS_NONCOMMERCIAL,
    RIGHTS_UNKNOWN,
    RIGHTS_VERIFIED,
    assess_presentation,
    assess_result,
    classify_provenance,
    classify_usage_rights,
)


def _item(**kw):
    base = {
        "product_name": "Aachi Chilli Powder",
        "brand": "Aachi",
        "category": "Spices",
        "image_url": "https://example.com/img.jpg",
        "source": "DDGS Images",
    }
    base.update(kw)
    return base


# ------------------------------------------------------------- provenance

def test_manufacturer_domain_classified():
    r = classify_provenance(_item(
        image_url="https://assets.unileversolutions.com/v1/1825112.png",
        source_url="https://www.unilever.com/closeup",
    ))
    assert r["provenance"] == PROVENANCE_MANUFACTURER
    assert "unileversolutions.com" in r["provenance_domain"] or "unilever" in r["provenance_domain"]


def test_retailer_domain_classified():
    r = classify_provenance(_item(
        image_url="https://m.media-amazon.com/images/I/61szrCRWOEL.jpg",
        source_url="https://www.amazon.in/dp/B00XX",
    ))
    assert r["provenance"] == PROVENANCE_ESTABLISHED_RETAILER


def test_unknown_domain_is_other_web_not_unknown():
    r = classify_provenance(_item(
        image_url="https://randomblog.example/pic.jpg",
        source_url="https://randomblog.example/post",
    ))
    assert r["provenance"] == PROVENANCE_OTHER_WEB
    assert r["provenance_domain"] == "randomblog.example"


def test_no_url_is_unknown_provenance():
    r = classify_provenance({"product_name": "x", "image_url": ""})
    assert r["provenance"] == PROVENANCE_UNKNOWN


def test_pinterest_is_not_manufacturer():
    r = classify_provenance(_item(
        image_url="https://i.pinimg.com/originals/ab/cd.jpg",
        source_url="https://in.pinterest.com/pin/123",
    ))
    assert r["provenance"] == PROVENANCE_OTHER_WEB


# -------------------------------------------------------- presentation

def test_promotional_title_lowers_presentation():
    clean = assess_presentation(_item(product_name="Aachi Chilli Powder 100g"))
    promo = assess_presentation(_item(product_name="Aachi Chilli Powder SALE OFFER BANNER"))
    assert promo["presentation_score"] < clean["presentation_score"]
    assert "promotional_or_template_title" in promo["presentation_flags"]


def test_manufacturer_domain_raises_presentation():
    mfr = assess_presentation(_item(
        image_url="https://assets.unileversolutions.com/v1/x.png",
        source_url="https://www.unileversolutions.com/x",
    ))
    other = assess_presentation(_item(
        image_url="https://randomblog.example/x.jpg",
        source_url="https://randomblog.example/x",
    ))
    assert mfr["presentation_score"] > other["presentation_score"]


def test_high_resolution_bonus():
    hi = assess_presentation(_item(resolution="4000 x 3000"))
    lo = assess_presentation(_item(resolution="200 x 150"))
    assert hi["presentation_score"] > lo["presentation_score"]


def test_white_background_never_fabricated():
    for title in ("Aachi Chilli Powder", "Buy Aachi Chilli Powder Online"):
        r = assess_presentation(_item(product_name=title))
        assert r["white_background"] in ("likely", "unknown", "unlikely")
    # Only explicit title evidence can claim 'likely'.
    r = assess_presentation(_item(product_name="Aachi Chilli Powder white background"))
    assert r["white_background"] == "likely"


# --------------------------------------------------------- usage rights

def test_check_site_placeholder_is_unknown_not_verified():
    r = classify_usage_rights(_item(
        license="DuckDuckGo Images (Check site for usage rights)",
    ))
    assert r["usage_rights"] == RIGHTS_UNKNOWN


def test_missing_license_is_unknown():
    r = classify_usage_rights(_item(license=None))
    assert r["usage_rights"] == RIGHTS_UNKNOWN


def test_cc0_is_verified():
    r = classify_usage_rights(_item(license="CC0 1.0 Public Domain"))
    assert r["usage_rights"] == RIGHTS_VERIFIED
    assert r["attribution_required"] is False


def test_cc_by_is_conditional_with_attribution():
    r = classify_usage_rights(_item(license="CC BY-SA 4.0"))
    assert r["usage_rights"] == RIGHTS_CONDITIONAL
    assert r["attribution_required"] is True


def test_noncommercial_is_flagged():
    r = classify_usage_rights(_item(license="CC BY-NC 4.0"))
    assert r["usage_rights"] == RIGHTS_NONCOMMERCIAL


def test_stock_agency_is_conditional():
    r = classify_usage_rights(_item(
        image_url="https://www.shutterstock.com/image-photo/x.jpg",
        source_url="https://www.shutterstock.com/image-photo/x",
    ))
    assert r["usage_rights"] == RIGHTS_CONDITIONAL


def test_all_rights_reserved_prohibited():
    r = classify_usage_rights(_item(license="All rights reserved"))
    assert r["usage_rights"] == "commercial_use_prohibited"


def test_assess_result_combines_dimensions():
    r = assess_result(_item(
        image_url="https://assets.unileversolutions.com/v1/x.png",
        source_url="https://www.unileversolutions.com/x",
        license="CC0",
    ))
    assert r["provenance"] == PROVENANCE_MANUFACTURER
    assert r["usage_rights"] == RIGHTS_VERIFIED
    assert "presentation_score" in r
