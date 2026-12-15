"""Stage 3.75 — Pillow-based secondary image quality scorer & perceptual-hash dedupe.

Used ONLY as a secondary ranking signal among candidates that already pass
MIN_RELEVANCE_THRESHOLD (0.70). Never rescues a candidate below 0.70.
Feature-flagged via QUALITY_SCORER_ENABLED (default false).
"""

import asyncio
import io
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
from PIL import Image

from app.services.image_validator import is_allowed_domain, is_valid_url_syntax

logger = logging.getLogger("store_image_finder.quality")

DEFAULT_QUALITY_TIMEOUT = float(os.getenv("QUALITY_DOWNLOAD_TIMEOUT", "4.0"))
DEFAULT_QUALITY_MAX_BYTES = int(os.getenv("QUALITY_MAX_IMAGE_BYTES", str(3 * 1024 * 1024)))
TARGET_MIN_SIDE_PX = 800
PHASH_MAX_HAMMING = int(os.getenv("QUALITY_PHASH_HAMMING", "6"))

_OVERLAY_TEXT_RE = re.compile(
    r"\b(?:watermark|shutterstock|alamy|istock|dreamstime|123rf|gettyimages|"
    r"collage|lifestyle|banner|promo|discount|combo\s+offer)\b",
    re.IGNORECASE,
)


def quality_scorer_enabled() -> bool:
    return os.getenv("QUALITY_SCORER_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


def compute_dhash(image: Image.Image) -> int:
    """Compute a 64-bit perceptual difference hash (uses imagehash if installed)."""
    try:
        import imagehash  # type: ignore
        return int(str(imagehash.dhash(image)), 16)
    except Exception:
        gray = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        px = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
        bits = 0
        for row in range(8):
            row_start = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if px[row_start + col] > px[row_start + col + 1] else 0)
        return bits


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def score_image_bytes(
    raw_bytes: bytes,
    title: str = "",
    url: str = "",
) -> Optional[Dict[str, Any]]:
    """Score decoded image bytes using Pillow. Returns None on decode failure."""
    try:
        im = Image.open(io.BytesIO(raw_bytes))
        im.load()
        if getattr(im, "is_animated", False):
            im.seek(0)
        im = im.convert("RGB")
    except Exception:
        return None

    w, h = im.size
    if w <= 0 or h <= 0:
        return None

    min_side = min(w, h)
    max_side = max(w, h)
    squareness = min_side / max_side  # 1.0 = square

    # 1. Resolution score (target >= 800px short side)
    if min_side >= TARGET_MIN_SIDE_PX:
        res_score = 1.0
    elif min_side >= 500:
        res_score = 0.70 + 0.30 * (min_side - 500) / 300.0
    elif min_side >= 250:
        res_score = 0.30 + 0.40 * (min_side - 250) / 250.0
    else:
        res_score = 0.05

    # 2. Near-square aspect ratio score
    if squareness >= 0.80:
        aspect_score = 0.85 + 0.15 * ((squareness - 0.80) / 0.20)
    elif squareness >= 0.50:
        aspect_score = 0.50 + 0.35 * ((squareness - 0.50) / 0.30)
    else:
        aspect_score = 0.15

    # 3. Border whiteness + clutter check
    thumb = im.copy()
    thumb.thumbnail((96, 96))
    tw, th = thumb.size
    pixels = thumb.load()
    band_x = max(1, tw // 7)
    band_y = max(1, th // 7)

    border_total = 0
    white_count = 0
    saturated_count = 0
    lumas: List[float] = []
    for y in range(th):
        for x in range(tw):
            if not (x < band_x or x >= tw - band_x or y < band_y or y >= th - band_y):
                continue
            r, g, b = pixels[x, y]
            border_total += 1
            spread = max(r, g, b) - min(r, g, b)
            if r > 225 and g > 225 and b > 225 and spread < 25:
                white_count += 1
            if spread > 45:
                saturated_count += 1
            lumas.append(0.299 * r + 0.587 * g + 0.114 * b)

    white_ratio = (white_count / border_total) if border_total else 0.0
    sat_ratio = (saturated_count / border_total) if border_total else 0.0
    luma_var = 0.0
    if lumas:
        mean_l = sum(lumas) / len(lumas)
        luma_var = sum((v - mean_l) ** 2 for v in lumas) / len(lumas)

    # 4. Penalties for watermarks, overlays, collage/lifestyle borders
    flags: List[str] = []
    penalty = 0.0
    if min_side < TARGET_MIN_SIDE_PX:
        flags.append("below_800px")
    if squareness < 0.60:
        flags.append("non_square")
    if white_ratio >= 0.70:
        flags.append("white_background")
    if sat_ratio > 0.35 and luma_var > 1800:
        flags.append("cluttered_border")
        penalty += 0.15
    if _OVERLAY_TEXT_RE.search(f"{title} {url}"):
        flags.append("overlay_or_stock_signal")
        penalty += 0.25

    dhash = compute_dhash(im)

    raw_score = (0.35 * res_score) + (0.25 * aspect_score) + (0.40 * white_ratio) - penalty
    quality_score = round(max(0.01, min(1.0, raw_score)), 3)

    return {
        "quality_score": quality_score,
        "width": w,
        "height": h,
        "min_side": min_side,
        "aspect_ratio": round(w / h, 3),
        "white_bg_ratio": round(white_ratio, 3),
        "dhash": dhash,
        "flags": flags,
    }


async def fetch_and_score_image(
    client: httpx.AsyncClient,
    url: str,
    title: str = "",
    timeout: float = DEFAULT_QUALITY_TIMEOUT,
    max_bytes: int = DEFAULT_QUALITY_MAX_BYTES,
) -> Optional[Dict[str, Any]]:
    """Download with size/timeout caps; fail open (returns None on fetch failure)."""
    if not is_valid_url_syntax(url) or not is_allowed_domain(url):
        return None
    try:
        async with client.stream(
            "GET",
            url,
            headers={"User-Agent": "StoreImageFinder/1.0"},
            timeout=timeout,
            follow_redirects=True,
        ) as resp:
            if resp.status_code != 200:
                return None
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            if ctype and not ctype.startswith("image/"):
                return None
            cl = resp.headers.get("content-length")
            if cl:
                try:
                    if int(cl) > max_bytes:
                        return None
                except ValueError:
                    pass
            chunks: List[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
            return score_image_bytes(b"".join(chunks), title=title, url=url)
    except Exception:
        return None


def deduplicate_by_phash(
    items_and_metrics: List[Tuple[Any, Optional[Dict[str, Any]]]],
    max_hamming: int = PHASH_MAX_HAMMING,
) -> List[Tuple[Any, Optional[Dict[str, Any]]]]:
    """Drop perceptual-hash near-duplicates, keeping the first (higher-ranked) item."""
    kept: List[Tuple[Any, Optional[Dict[str, Any]]]] = []
    seen_hashes: List[int] = []
    for item, metrics in items_and_metrics:
        dh = metrics.get("dhash") if metrics else None
        if dh is not None and any(hamming_distance(dh, h) <= max_hamming for h in seen_hashes):
            continue
        if dh is not None:
            seen_hashes.append(dh)
        kept.append((item, metrics))
    return kept


async def apply_secondary_quality_ranking(
    results: List[Any],
    timeout: float = DEFAULT_QUALITY_TIMEOUT,
) -> List[Any]:
    """Re-order already-relevant results using Pillow quality as secondary signal
    and deduplicate perceptual duplicates. Fails open on fetch errors.
    """
    if not results or not quality_scorer_enabled():
        return results

    limits = httpx.Limits(max_keepalive_connections=8, max_connections=16)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        metrics_list = await asyncio.gather(
            *[
                fetch_and_score_image(
                    client,
                    getattr(r, "image_url", ""),
                    title=getattr(r, "product_name", "") or "",
                    timeout=timeout,
                )
                for r in results
            ],
            return_exceptions=True,
        )

    paired: List[Tuple[Any, Optional[Dict[str, Any]]]] = []
    for r, m in zip(results, metrics_list):
        paired.append((r, None if isinstance(m, Exception) else m))

    # Primary sort key stays identity (relevance, match_type); quality breaks ties
    # and lifts cleaner/higher-res packshots within the same relevance tier.
    paired.sort(
        key=lambda pair: (
            round(float(getattr(pair[0], "relevance", 0.0) or 0.0), 2),
            1 if getattr(pair[0], "match_type", "") == "exact_product" else 0,
            pair[1]["quality_score"] if pair[1] else 0.50,
        ),
        reverse=True,
    )
    deduped = deduplicate_by_phash(paired)
    return [item for item, _ in deduped]
