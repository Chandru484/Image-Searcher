"""Stage 3.79 — Offline Catalogue Builder CLI (laptop-only, not part of Render runtime).

Resolves a product list using the production pipeline, applies Stage 3.75
Pillow quality scoring + pHash deduplication, optionally checks brand & size
text on the packaging via PaddleOCR (--ocr), and writes verified results to
MongoDB only when --dry-run is NOT set.
"""

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv()

from app.database.mongodb import is_mongo_connected, save_search_response_to_mongo
from app.services.cache_warmer import read_product_list
from app.services.image_quality import apply_secondary_quality_ranking
from app.services.image_search import ImageSearchService
from app.services.query_processor import normalize_text, process_query

_SIZE_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:kg|gm?|ml|l|ltr))\b", re.IGNORECASE)


def check_ocr_text_match(
    ocr_text: str,
    brand: Optional[str],
    size: Optional[str],
) -> Dict[str, Any]:
    """Check whether expected brand and/or size text appear in OCR output."""
    norm_ocr = normalize_text(ocr_text).replace(" ", "")
    brand_ok = True
    size_ok = True
    if brand:
        b_norm = normalize_text(brand).replace(" ", "")
        brand_ok = b_norm in norm_ocr
    if size:
        s_norm = normalize_text(size).replace(" ", "")
        size_ok = s_norm in norm_ocr
    return {"brand_matched": brand_ok, "size_matched": size_ok, "passed": brand_ok and size_ok}


def run_paddle_ocr_on_bytes(image_bytes: bytes) -> Optional[str]:
    """Opt-in PaddleOCR helper. Returns None if paddleocr is not installed."""
    try:
        from paddleocr import PaddleOCR  # type: ignore
        import numpy as np  # type: ignore
        from PIL import Image
        import io
    except ImportError:
        return None

    im = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
    res = ocr.ocr(np.array(im), cls=True)
    lines: List[str] = []
    for page in res or []:
        for line in page or []:
            if len(line) >= 2 and isinstance(line[1], (list, tuple)):
                lines.append(str(line[1][0]))
    return " ".join(lines)


async def build_catalogue(
    products: List[str],
    limit: int = 5,
    dry_run: bool = True,
    use_ocr: bool = False,
) -> List[Dict[str, Any]]:
    os.environ["QUALITY_SCORER_ENABLED"] = "true"
    svc = ImageSearchService()
    report: List[Dict[str, Any]] = []

    for q in products:
        qi = process_query(q)
        resp = await svc.search(q, limit=limit)
        scored = await apply_secondary_quality_ranking(resp.results)

        kept = []
        if use_ocr and scored:
            m_sz = _SIZE_RE.search(qi.normalized_query)
            req_size = m_sz.group(1) if m_sz else None
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                for item in scored:
                    try:
                        r = await client.get(item.image_url)
                        text = run_paddle_ocr_on_bytes(r.content) if r.status_code == 200 else None
                    except Exception:
                        text = None
                    if text is None:
                        # Fail open if PaddleOCR is not installed or fetch fails
                        kept.append(item)
                    else:
                        chk = check_ocr_text_match(text, qi.brand, req_size)
                        if chk["passed"]:
                            kept.append(item)
        else:
            kept = scored

        action = "would_write" if dry_run else "skipped_no_mongo"
        if not dry_run and kept and is_mongo_connected():
            ok = save_search_response_to_mongo({
                "query": q,
                "normalized_query": qi.normalized_query,
                "original_query": resp.original_query,
                "translated_query": resp.translated_query,
                "brand": resp.brand,
                "category": resp.category,
                "detected_language": resp.detected_language,
                "unbranded_only": False,
                "images": [i.model_dump() for i in kept],
            })
            action = "written" if ok else "write_failed"
        elif not kept:
            action = "zero_results"

        report.append({
            "query": q,
            "action": action,
            "count": len(kept),
            "top_urls": [i.image_url for i in kept[:3]],
        })

    return report


def main():
    ap = argparse.ArgumentParser(description="Offline StoreImage catalogue builder (laptop-only)")
    ap.add_argument("--input", required=True, help="Path to TXT or CSV product list")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true", help="Report what would be written without touching MongoDB")
    ap.add_argument("--ocr", action="store_true", help="Enable optional PaddleOCR pack verification")
    args = ap.parse_args()

    products = read_product_list(args.input)
    rows = asyncio.run(build_catalogue(products, limit=args.limit, dry_run=args.dry_run, use_ocr=args.ocr))
    print(json.dumps({"dry_run": args.dry_run, "total": len(rows), "items": rows}, indent=2))


if __name__ == "__main__":
    main()
