"""Stage 3.62B — independent image assessment dimensions.

Implements the product-image quality contract
(docs/PRODUCT_IMAGE_QUALITY_CONTRACT.md): every accepted image is evaluated
on FOUR independent dimensions, never collapsed into one opaque score:

  A. Product identity      -> existing image_ranker.calculate_relevance
  B. Provenance confidence -> classify_provenance()
  C. Presentation quality  -> assess_presentation()
  D. Usage rights          -> classify_usage_rights()

All classifiers are deterministic, metadata-only heuristics: no computer-
vision models, no paid APIs, Render-compatible. They classify *evidence*;
they never invent manufacturer, authorization or license status.
"""

import re
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from app.services.query_processor import normalize_text


# ---------------------------------------------------------------------------
# B. Provenance — who actually published the image, independent of which
#    search provider returned it.
# ---------------------------------------------------------------------------

PROVENANCE_MANUFACTURER = "manufacturer_official"
PROVENANCE_AUTHORIZED_RETAILER = "authorized_retailer"
PROVENANCE_ESTABLISHED_RETAILER = "established_retailer"
PROVENANCE_OTHER_WEB = "other_web_source"
PROVENANCE_UNKNOWN = "unknown"

# Official manufacturer domains. Conservative seed: only domains that are the
# manufacturer's own site or official asset CDN. A domain match is evidence
# of origin, NOT proof the image shows the requested product - identity is
# still verified independently by the ranker.
MANUFACTURER_DOMAINS = {
    "unileversolutions.com",       # Unilever official asset CDN (Closeup, Vim...)
    "unilever.com",                # Unilever corporate site
    "aachifoods.com",              # Aachi Foods official store
    "amul.com",                    # Gujarat Co-operative Milk Marketing
    "nestle.in",
    "britannia.co.in",
    "parleproducts.com",
    "dabur.com",
    "patanjaliayurved.com",
    "haldiram.com",
    "godrej.com",
    "reckitt.com",
    "marico.com",
    "itcportal.com",
}

# Established retail / catalogue domains. These are large, identifiable
# retailers - NOT verified "authorized" stockists, so they classify as
# established_retailer. authorized_retailer is reserved for evidence we do
# not currently have (e.g. brand-verified stockist lists).
ESTABLISHED_RETAILER_DOMAINS = {
    "amazon.in", "amazon.com",
    "flipkart.com",
    "bigbasket.com", "bbassets.com",
    "instamart.com", "swiggy.com",
    "zepto.co.in", "zeptonow.com",
    "blinkit.com",
    "instacart.com",
    "desiclik.com",
    "sandhai.ae",
    "kpnfresh.com",
    "dailycart.com",
    "walmart.com", "target.com",
    "carrefour.com",
}


def _domain_of(url: Optional[str]) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url if "://" in url else f"https://{url}").netloc.lower()
    except Exception:
        return ""
    host = host.split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def _domain_matches(domain: str, known: set) -> bool:
    return any(domain == k or domain.endswith("." + k) for k in known)


def classify_provenance(result: Dict[str, Any]) -> Dict[str, Any]:
    """Classify the actual image origin. Uses source_url first (the page the
    image came from), then image_url/thumbnail_url host."""
    image_url = result.get("image_url") or ""
    source_url = result.get("source_url") or ""
    domain = _domain_of(source_url) or _domain_of(image_url) or _domain_of(
        result.get("thumbnail_url")
    )

    if not domain:
        return {
            "provenance": PROVENANCE_UNKNOWN,
            "provenance_domain": "",
            "provenance_evidence": "no source or image URL domain available",
        }

    if _domain_matches(domain, MANUFACTURER_DOMAINS):
        category, evidence = (
            PROVENANCE_MANUFACTURER,
            f"image hosted on manufacturer domain {domain}",
        )
    elif _domain_matches(domain, ESTABLISHED_RETAILER_DOMAINS):
        category, evidence = (
            PROVENANCE_ESTABLISHED_RETAILER,
            f"image hosted on established retailer domain {domain}",
        )
    else:
        category, evidence = (
            PROVENANCE_OTHER_WEB,
            f"image hosted on non-retailer domain {domain}",
        )

    return {
        "provenance": category,
        "provenance_domain": domain,
        "provenance_evidence": evidence,
    }


# ---------------------------------------------------------------------------
# C. Presentation quality - metadata heuristics only. We cannot inspect
#    pixels without a vision model, so white-background status is reported
#    honestly as likely/unknown/unlikely rather than fabricated.
# ---------------------------------------------------------------------------

# Title/source-page words that indicate non-catalogue presentation.
PRESENTATION_NEGATIVE_PHRASES = {
    "sale", "discount", "offer banner", "promotional", "poster", "wallpaper",
    "banner", "advertisement", "ad template", "logo", "vector", "clipart",
    "clip art", "mockup", "mock up", "psd", "photoshop", "collage",
    "wallpaper", "background", "hd wallpaper", "4k wallpaper",
}
PRESENTATION_POSITIVE_PHRASES = {
    "product", "packshot", "pack shot", "isolated", "white background",
    "catalogue", "catalog", "studio", "packaging",
}

# Domains whose imagery tends to be non-catalogue presentation.
NON_CATALOGUE_DOMAIN_HINTS = (
    "pinterest.", "pinterest.com",
    "blogspot.", "wordpress.com",
    "wikipedia.org", "wikimedia.org",
    "reddit.com", "quora.com",
    "facebook.com", "instagram.com",
    "youtube.com", "youtu.be",
)

# Stock agencies: presentation is usually clean, but usage rights are
# managed (handled by classify_usage_rights).
STOCK_AGENCY_DOMAINS = {
    "shutterstock.com", "gettyimages.com", "istockphoto.com",
    "alamy.com", "dreamstime.com", "vecteezy.com", "freepik.com",
    "123rf.com", "depositphotos.com", "adobestock.com",
}

# ---------------------------------------------------------------------------
# Source-page type (Stage 3.64): a page that merely mentions the product is
# not a product listing. News articles, packaging-design portfolios and
# company pages are classified honestly so callers can distinguish a
# genuine sellable-product photograph from editorial imagery.
# ---------------------------------------------------------------------------

PAGE_TYPE_PRODUCT_LISTING = "product_listing"
PAGE_TYPE_EDITORIAL = "editorial"
PAGE_TYPE_DESIGN_PORTFOLIO = "design_portfolio"
PAGE_TYPE_UNKNOWN = "unknown"

# News / trade-press domains: imagery is editorial, not a catalogue shot.
EDITORIAL_DOMAIN_HINTS = (
    "tribuneindia.com", "timesofindia.indiatimes.com", "indiatimes.com",
    "hindustantimes.com", "livemint.com", "economictimes.indiatimes.com",
    "ndtv.com", "news18.com", "thehindu.com", "indianexpress.com",
    "outlookindia.com", "business-standard.com", "moneycontrol.com",
    "techcircle.in", "foodinfotech.com", "foodpackagingnetwork.com",
    "packagingeurope.com", "packworld.com", "reuters.com", "bbc.com",
    "cnn.com", "nytimes.com", "theguardian.com", "techcrunch.com",
)
EDITORIAL_PATH_HINTS = (
    "/news/", "/article", "/articles/", "/press-release",
    "/pressrelease", "/blog/", "/opinion/",
)
# Portfolio / packaging-design showcase pages: mockups and case studies,
# not photographs of the sellable product.
DESIGN_PORTFOLIO_PATH_HINTS = (
    "packaging-design", "/portfolio", "case-study", "case_study",
    "/our-work", "/designs/", "brand-identity",
)
# B2B marketplaces host genuine seller product listings.
MARKETPLACE_DOMAINS = {
    "indiamart.com", "tradeindia.com", "exportersindia.com",
    "alibaba.com", "globalsources.com", "made-in-china.com",
    "exportersindia.in",
}
# Retailer product-page path shapes (best-effort; domain lists above
# already cover the major ones).
LISTING_PATH_HINTS = (
    "/products/", "/product/", "/pd/", "/proddetail", "/prn/",
    "/p/", "/item/", "/listing/",
)


def classify_page_type(result: Dict[str, Any]) -> Dict[str, Any]:
    """Classify the source page as product_listing / editorial /
    design_portfolio / unknown from domain and URL-path evidence only.
    Never infers visual suitability from the URL alone."""
    source_url = result.get("source_url") or ""
    domain = _domain_of(source_url) or _domain_of(result.get("image_url") or "")
    path = ""
    try:
        path = urlparse(source_url if "://" in source_url else f"https://{source_url}").path.lower()
    except Exception:
        path = ""

    if not domain and not path:
        return {"page_type": PAGE_TYPE_UNKNOWN, "page_type_evidence": "no source URL"}

    if any(h in domain for h in EDITORIAL_DOMAIN_HINTS) or any(
        h in path for h in EDITORIAL_PATH_HINTS
    ):
        return {
            "page_type": PAGE_TYPE_EDITORIAL,
            "page_type_evidence": f"editorial/news page on {domain or 'unknown domain'}",
        }
    if any(h in path for h in DESIGN_PORTFOLIO_PATH_HINTS):
        return {
            "page_type": PAGE_TYPE_DESIGN_PORTFOLIO,
            "page_type_evidence": f"packaging-design/portfolio page on {domain or 'unknown domain'}",
        }
    if _domain_matches(domain, MARKETPLACE_DOMAINS) or any(
        h in path for h in LISTING_PATH_HINTS
    ):
        return {
            "page_type": PAGE_TYPE_PRODUCT_LISTING,
            "page_type_evidence": f"product listing page on {domain or 'unknown domain'}",
        }
    return {
        "page_type": PAGE_TYPE_UNKNOWN,
        "page_type_evidence": f"unclassified page on {domain or 'unknown domain'}",
    }


def _parse_resolution(text: Optional[str]):
    """Parse '2736 x 3648' style resolution -> megapixels or None."""
    if not text:
        return None
    m = re.search(r"(\d{3,5})\s*[x×]\s*(\d{3,5})", str(text))
    if not m:
        return None
    try:
        return (int(m.group(1)) * int(m.group(2))) / 1_000_000.0
    except (ValueError, ZeroDivisionError):
        return None


def assess_presentation(result: Dict[str, Any]) -> Dict[str, Any]:
    """Heuristic presentation score 0.0-1.0 plus flags and an honest
    white-background assessment. Starts neutral at 0.5 and adjusts on
    metadata evidence; it is a ranking signal, not an acceptance gate."""
    score = 0.5
    flags = []

    title = normalize_text(result.get("product_name") or "")
    source_url = result.get("source_url") or ""
    domain = _domain_of(source_url) or _domain_of(result.get("image_url") or "")

    page = classify_page_type(result)
    page_type = page["page_type"]

    # --- negative presentation evidence -------------------------------------
    if page_type == PAGE_TYPE_EDITORIAL:
        score -= 0.20
        flags.append("editorial_page")
    elif page_type == PAGE_TYPE_DESIGN_PORTFOLIO:
        score -= 0.15
        flags.append("design_portfolio_page")
    elif page_type == PAGE_TYPE_PRODUCT_LISTING:
        score += 0.05
        flags.append("product_listing_page")

    # --- negative presentation evidence (title/domain phrases) ---------------
    if any(p in title for p in PRESENTATION_NEGATIVE_PHRASES):
        score -= 0.30
        flags.append("promotional_or_template_title")
    if any(h in domain for h in NON_CATALOGUE_DOMAIN_HINTS):
        score -= 0.15
        flags.append("non_catalogue_domain")
    if _domain_matches(domain, STOCK_AGENCY_DOMAINS):
        # Clean presentation but rights-managed; neutral for presentation.
        flags.append("stock_agency_source")

    # --- positive presentation evidence -------------------------------------
    if any(p in title for p in PRESENTATION_POSITIVE_PHRASES):
        score += 0.10
        flags.append("catalogue_language_title")
    if _domain_matches(domain, MANUFACTURER_DOMAINS | ESTABLISHED_RETAILER_DOMAINS):
        score += 0.15
        flags.append("retailer_or_manufacturer_domain")

    # --- resolution ----------------------------------------------------------
    mp = _parse_resolution(result.get("resolution"))
    if mp is not None:
        if mp >= 1.0:
            score += 0.10
            flags.append("high_resolution")
        elif mp < 0.3:
            score -= 0.15
            flags.append("low_resolution")

    score = max(0.0, min(1.0, round(score, 2)))

    # White background cannot be verified without pixels. Report honestly.
    if "white background" in title or "isolated" in title:
        white_bg = "likely"
    elif flags:
        white_bg = "unknown"
    else:
        white_bg = "unknown"

    return {
        "presentation_score": score,
        "presentation_flags": flags,
        "white_background": white_bg,
        **page,
    }


# ---------------------------------------------------------------------------
# D. Commercial usage rights - separate from suitability. Unknown stays
#    unknown; placeholders like "Check site for usage rights" are NOT
#    verified permission.
# ---------------------------------------------------------------------------

RIGHTS_VERIFIED = "commercial_use_verified"
RIGHTS_CONDITIONAL = "commercial_use_conditional"
RIGHTS_NONCOMMERCIAL = "noncommercial_only"
RIGHTS_UNKNOWN = "rights_unknown"
RIGHTS_PROHIBITED = "commercial_use_prohibited"

_RIGHTS_KNOWN_DOMAINS = {
    "commons.wikimedia.org", "upload.wikimedia.org",
    "openverse.org", "wordpress.org",
}


def classify_usage_rights(result: Dict[str, Any]) -> Dict[str, Any]:
    license_text = normalize_text(result.get("license") or "")
    creator = result.get("creator") or ""
    source = normalize_text(result.get("source") or "")
    domain = _domain_of(result.get("source_url") or "") or _domain_of(
        result.get("image_url") or ""
    )

    attribution_required = False
    evidence = ""

    # --- explicit non-commercial markers ------------------------------------
    if re.search(r"\b(cc[\s-]?by[\s-]?nc|non[\s-]?commercial|nc\b.*license|educational use only)\b", license_text):
        return _rights(RIGHTS_NONCOMMERCIAL, "license declares non-commercial terms", attribution_required=False)

    # --- explicit prohibition -------------------------------------------------
    if "prohibited" in license_text or "all rights reserved" in license_text:
        return _rights(RIGHTS_PROHIBITED, "license text prohibits reuse", attribution_required)

    # --- verified-free licenses ----------------------------------------------
    if re.search(r"\b(cc0|public domain|pdm|cc[\s-]?0)\b", license_text) or "public domain" in license_text:
        return _rights(RIGHTS_VERIFIED, "public domain / CC0 dedication", attribution_required=False)

    # --- conditional licenses (attribution / share-alike) ---------------------
    if re.search(r"\bcc[\s-]?by\b", license_text):
        attribution_required = True
        return _rights(RIGHTS_CONDITIONAL, "Creative Commons BY license requires attribution", attribution_required)
    if re.search(r"\b(odbl|share[\s-]?alike|cc[\s-]?sa)\b", license_text):
        attribution_required = True
        return _rights(RIGHTS_CONDITIONAL, "share-alike license terms apply", attribution_required)

    # --- stock agencies: usable only under a paid license ----------------------
    if _domain_matches(domain, STOCK_AGENCY_DOMAINS):
        return _rights(RIGHTS_CONDITIONAL, "rights-managed stock agency; commercial license required", attribution_required)

    # --- fact-provider databases ------------------------------------------------
    if source in ("open food facts", "open beauty facts", "openverse", "wikimedia commons"):
        # These carry real license metadata; anything unrecognized stays unknown.
        if "cc" in license_text or "odbl" in license_text or "public domain" in license_text:
            attribution_required = True
            return _rights(RIGHTS_CONDITIONAL, f"{source} license terms apply", attribution_required)
        return _rights(RIGHTS_UNKNOWN, f"{source} image without explicit license metadata", attribution_required)

    # --- DDGS and everything else ------------------------------------------------
    if "check site" in license_text or not license_text.strip():
        return _rights(RIGHTS_UNKNOWN, "no license evidence; 'check site' placeholders are not permission", attribution_required)

    return _rights(RIGHTS_UNKNOWN, "unrecognized license text", attribution_required)


def _rights(category: str, evidence: str, attribution_required: bool) -> Dict[str, Any]:
    return {
        "usage_rights": category,
        "usage_rights_evidence": evidence,
        "attribution_required": bool(attribution_required),
    }


def assess_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """All three non-identity dimensions for one candidate result."""
    out = {}
    out.update(classify_provenance(result))
    out.update(assess_presentation(result))
    out.update(classify_usage_rights(result))
    return out


__all__ = [
    "PROVENANCE_MANUFACTURER", "PROVENANCE_AUTHORIZED_RETAILER",
    "PROVENANCE_ESTABLISHED_RETAILER", "PROVENANCE_OTHER_WEB", "PROVENANCE_UNKNOWN",
    "RIGHTS_VERIFIED", "RIGHTS_CONDITIONAL", "RIGHTS_NONCOMMERCIAL",
    "RIGHTS_UNKNOWN", "RIGHTS_PROHIBITED",
    "classify_provenance", "assess_presentation", "classify_usage_rights",
    "classify_page_type", "assess_result",
    "PAGE_TYPE_PRODUCT_LISTING", "PAGE_TYPE_EDITORIAL",
    "PAGE_TYPE_DESIGN_PORTFOLIO", "PAGE_TYPE_UNKNOWN",
]
