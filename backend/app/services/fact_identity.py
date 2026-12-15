"""Stage 3.77 — Fact providers as identity/query-enrichment source.

Extracts confirmed brand, variant, package size, and barcode from Open Food /
Beauty / Products Facts records to build more precise queries for other image
providers, while demoting crowdsourced fact photos when feature-flagged.
"""

import os
import re
from typing import Any, Dict, List, Optional

from app.services.query_processor import ProcessedQuery, normalize_text

FACT_PROVIDERS = {
    "Open Food Facts",
    "Open Beauty Facts",
    "Open Products Facts",
}

_BARCODE_RE = re.compile(r"/product/(\d{8,14})(?:/|$)")
_SIZE_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:kg|gm?|ml|l|ltr))\b", re.IGNORECASE)


def fact_demote_photos_enabled() -> bool:
    return os.getenv("FACT_DEMOTE_PHOTOS_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


def fact_identity_enrichment_enabled() -> bool:
    return os.getenv("FACT_IDENTITY_ENRICHMENT_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


def extract_fact_identity_hints(
    fact_results: List[Dict[str, Any]],
    query_info: ProcessedQuery,
) -> Dict[str, Optional[str]]:
    """Extract confirmed brand, product/variant, size, and barcode from fact hits."""
    q_norm = query_info.normalized_query
    q_brand = normalize_text(query_info.brand or "")

    for item in fact_results:
        if item.get("source") not in FACT_PROVIDERS:
            continue
        title = (item.get("product_name") or "").strip()
        brand = (item.get("brand") or "").strip()
        source_url = item.get("source_url") or ""
        if q_brand and brand and q_brand not in normalize_text(brand) and normalize_text(brand) not in q_brand:
            continue

        barcode = None
        m_bc = _BARCODE_RE.search(source_url)
        if m_bc:
            barcode = m_bc.group(1)

        size = None
        m_sz = _SIZE_RE.search(title)
        if m_sz:
            size = m_sz.group(1).lower().replace(" ", "")

        enriched_parts = []
        if brand and normalize_text(brand) not in q_norm:
            enriched_parts.append(brand)
        enriched_parts.append(query_info.raw_query.strip())
        if size and size not in q_norm.replace(" ", ""):
            enriched_parts.append(size)

        return {
            "brand": brand or query_info.brand,
            "variant": title or None,
            "size": size,
            "barcode": barcode,
            "enriched_query": " ".join(enriched_parts).strip(),
        }

    return {
        "brand": query_info.brand,
        "variant": None,
        "size": None,
        "barcode": None,
        "enriched_query": query_info.raw_query.strip(),
    }
