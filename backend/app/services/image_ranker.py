import re
from typing import List, Tuple
from app.schemas.image_schema import ImageResult
from app.services.query_processor import ProcessedQuery, normalize_text


def tokenize(text: str) -> List[str]:
    """Extract lowercase alphanumeric tokens."""
    if not text:
        return []
    return re.findall(r"\b\w+\b", text.lower())


def calculate_relevance(
    result: dict,
    query_info: ProcessedQuery,
) -> Tuple[float, str]:
    """
    Deterministically calculate relevance score (0.0 to 1.0) and assign match_type:
    - exact_product
    - same_brand
    - category_match
    - generic_keyword
    
    Special support for Unbranded / Commodity search:
    - When user requests unbranded_only: penalizes/discards branded items; boosts unbranded photographs.
    - When user searches a generic query without brand (e.g. 'Apple', 'Tomato', 'Soap', 'Salt'):
      unbranded photographs from Wikimedia Commons / Openverse are prioritized above third-party commercial packaging.
    - When user explicitly searches a brand (e.g. 'Dove Soap', 'Tata Salt'):
      exact brand match is prioritized.
    """
    prod_name = normalize_text(result.get("product_name", ""))
    raw_brand = result.get("brand")
    brand = normalize_text(raw_brand or "")
    cat = result.get("category", "")
    
    is_unbranded = (
        bool(result.get("is_unbranded"))
        or (result.get("source") in ("Wikimedia Commons", "Openverse"))
        or not bool(raw_brand)
    )

    # 1. If unbranded_only was requested: drop any item that has a brand or is from branded packaging
    if query_info.unbranded_only:
        if not is_unbranded and brand:
            return 0.10, "generic_keyword"

    query_norm = query_info.normalized_query
    query_tokens = set(tokenize(query_norm))
    prod_tokens = set(tokenize(prod_name))

    if not prod_name:
        return (0.50 if is_unbranded else 0.35), "generic_keyword"

    # Check Exact Brand Match
    brand_matched = False
    if query_info.brand:
        q_brand = normalize_text(query_info.brand)
        if q_brand in brand or q_brand in prod_name or brand in q_brand:
            brand_matched = True

    # Check Exact Title / Product Name Match
    is_exact_phrase = (query_norm == prod_name) or (query_norm in prod_name) or (prod_name in query_norm)
    
    # Also check against cleaned terms if available (e.g. 'soap' for 'dove soap')
    cleaned_norm = normalize_text(query_info.cleaned_terms)
    cleaned_tokens = set(tokenize(cleaned_norm))
    if cleaned_norm and (cleaned_norm in prod_name or prod_name in cleaned_norm):
        is_exact_phrase = True
        
    token_overlap = len(query_tokens & prod_tokens) / max(len(query_tokens), 1)
    if cleaned_tokens:
        cleaned_overlap = len(cleaned_tokens & prod_tokens) / max(len(cleaned_tokens), 1)
        token_overlap = max(token_overlap, cleaned_overlap)

    # Scenario A: User explicitly searched a brand (e.g. 'Tata Salt', 'Dove Soap')
    if query_info.brand:
        # Exact product name + brand match
        if brand_matched and (is_exact_phrase or token_overlap >= 0.8):
            score = 0.95 + min(0.05, 0.05 * token_overlap)
            return round(score, 2), "exact_product"

        # Same brand and relevant product category
        if brand_matched:
            score = 0.80 + (0.08 * token_overlap)
            return round(score, 2), "same_brand"

        # Unbranded commodity fallback when brand was asked (e.g. unbranded salt photo for Tata Salt query)
        if is_unbranded and (is_exact_phrase or token_overlap >= 0.8):
            return 0.78, "generic_keyword"

    # Scenario B: User did NOT specify a brand (generic commodity search, e.g. 'Soap', 'Salt', 'Apple', 'Tomato')
    # or User requested unbranded_only
    if is_unbranded:
        # Pure commodity / unbranded photograph of the item
        if is_exact_phrase or token_overlap >= 0.8:
            score = 0.96 + min(0.04, 0.04 * token_overlap)
            return round(score, 2), "exact_product"

        if cat and (cat == query_info.category or query_info.is_fresh_produce) and token_overlap > 0:
            score = 0.85 + (0.10 * token_overlap)
            return round(score, 2), "category_match"

        score = 0.70 + (0.15 * token_overlap)
        return round(score, 2), "generic_keyword"

    # Scenario C: Third-party branded packaging when user did NOT ask for a brand
    if is_exact_phrase or token_overlap == 1.0:
        score = 0.82 + (0.05 * token_overlap)
        return round(score, 2), "exact_product"

    if cat and cat == query_info.category and (token_overlap > 0 or query_info.is_fresh_produce):
        score = 0.65 + (0.10 * token_overlap)
        return round(score, 2), "category_match"

    score = 0.45 + (0.15 * token_overlap)
    return round(score, 2), "generic_keyword"


def rank_and_filter_results(
    raw_results: List[dict],
    query_info: ProcessedQuery,
    limit: int = 5,
) -> List[ImageResult]:
    """
    Scores, assigns match_type, sorts by descending relevance, and trims to limit.
    Filters out results with very low relevance (< 0.35) or branded results if unbranded_only.
    """
    scored_items: List[ImageResult] = []

    for item in raw_results:
        is_unbranded = (
            bool(item.get("is_unbranded"))
            or (item.get("source") in ("Wikimedia Commons", "Openverse"))
            or not bool(item.get("brand"))
        )

        if query_info.unbranded_only and not is_unbranded:
            # Exclude branded items in unbranded_only mode
            continue

        relevance, match_type = calculate_relevance(item, query_info)
        if relevance < 0.35:
            # Drop unrelated filler
            continue

        scored_item = ImageResult(
            product_name=item.get("product_name") or query_info.raw_query,
            brand=None if is_unbranded else (item.get("brand") or query_info.brand),
            category=item.get("category") or query_info.category,
            image_url=item["image_url"],
            thumbnail_url=item.get("thumbnail_url") or item["image_url"],
            source=item.get("source", "Unknown Source"),
            source_url=item.get("source_url"),
            license=item.get("license"),
            creator=item.get("creator"),
            match_type=match_type,
            relevance=relevance,
            is_unbranded=is_unbranded,
        )
        scored_items.append(scored_item)

    # Sort primarily by Google Images priority (searched first), then relevance descending
    scored_items.sort(
        key=lambda x: (
            1 if "Google Images" in x.source else 0,
            x.relevance,
            1 if x.is_unbranded and not query_info.brand else 0,
            1 if x.match_type == "exact_product" else (0.8 if x.match_type == "same_brand" else 0.5),
            1 if x.thumbnail_url else 0,
        ),
        reverse=True,
    )

    return scored_items[:limit]
