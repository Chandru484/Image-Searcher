"""Stage 3.75 — Pillow secondary quality scorer and perceptual-hash deduplication tests."""
import io
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from app.schemas.image_schema import ImageResult
from app.services import image_quality as iq


def _make_png(width: int, height: int, bg=(255, 255, 255), box_color=(200, 30, 30), cluttered_border=False) -> bytes:
    im = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(im)
    if cluttered_border:
        for i in range(0, width, 12):
            draw.line([(i, 0), (width - i, height)], fill=(20, 180, 40), width=4)
            draw.line([(0, i % height), (width, (i * 3) % height)], fill=(220, 40, 20), width=4)
    # Draw centered product box
    draw.rectangle(
        [width // 4, height // 4, (3 * width) // 4, (3 * height) // 4],
        fill=box_color,
    )
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_quality_scorer_disabled_by_default(monkeypatch):
    monkeypatch.delenv("QUALITY_SCORER_ENABLED", raising=False)
    assert iq.quality_scorer_enabled() is False


def test_high_res_square_white_bg_beats_small_cluttered_banner():
    good_bytes = _make_png(900, 900, bg=(255, 255, 255), box_color=(180, 20, 20))
    small_bytes = _make_png(200, 200, bg=(255, 255, 255))
    banner_bytes = _make_png(1000, 300, bg=(120, 90, 60), cluttered_border=True)

    good = iq.score_image_bytes(good_bytes, title="Aachi Chilli Powder 100g")
    small = iq.score_image_bytes(small_bytes, title="Aachi Chilli Powder 100g")
    banner = iq.score_image_bytes(banner_bytes, title="Shutterstock collage banner")

    assert good is not None and small is not None and banner is not None
    assert good["min_side"] == 900
    assert "white_background" in good["flags"]
    assert "below_800px" in small["flags"]
    assert "non_square" in banner["flags"]
    assert "overlay_or_stock_signal" in banner["flags"]
    assert good["quality_score"] > small["quality_score"]
    assert good["quality_score"] > banner["quality_score"]


def test_perceptual_hash_deduplication():
    img1 = _make_png(800, 800, bg=(255, 255, 255), box_color=(180, 20, 20))
    # Resize same image -> near-identical dHash
    im_small = Image.open(io.BytesIO(img1)).resize((400, 400))
    buf = io.BytesIO()
    im_small.save(buf, format="PNG")
    img2 = buf.getvalue()

    # Different visual pattern
    img3 = _make_png(800, 800, bg=(255, 255, 255), box_color=(20, 40, 200), cluttered_border=True)

    m1 = iq.score_image_bytes(img1)
    m2 = iq.score_image_bytes(img2)
    m3 = iq.score_image_bytes(img3)
    assert iq.hamming_distance(m1["dhash"], m2["dhash"]) <= 6

    deduped = iq.deduplicate_by_phash([("r1", m1), ("r2", m2), ("r3", m3)])
    assert [x[0] for x in deduped] == ["r1", "r3"]


@pytest.mark.asyncio
async def test_secondary_ranking_fails_open_and_prefers_better_quality(monkeypatch):
    monkeypatch.setenv("QUALITY_SCORER_ENABLED", "true")

    r_low = ImageResult(
        product_name="Pears Blue Soap", category="Personal Care",
        image_url="https://img.example.com/low.png", source="DDGS Images",
        match_type="exact_product", relevance=1.0,
    )
    r_high = ImageResult(
        product_name="Pears Blue Soap", category="Personal Care",
        image_url="https://img.example.com/high.png", source="DDGS Images",
        match_type="exact_product", relevance=1.0,
    )
    r_unfetched = ImageResult(
        product_name="Pears Blue Soap", category="Personal Care",
        image_url="https://img.example.com/timeout.png", source="DDGS Images",
        match_type="exact_product", relevance=1.0,
    )

    good_m = iq.score_image_bytes(_make_png(900, 900, bg=(255, 255, 255)))
    low_m = iq.score_image_bytes(_make_png(220, 220, bg=(100, 100, 100), cluttered_border=True))

    async def fake_fetch(client, url, title="", timeout=4.0):
        if "high" in url:
            return good_m
        if "low" in url:
            return low_m
        return None  # fail open

    monkeypatch.setattr(iq, "fetch_and_score_image", fake_fetch)
    ranked = await iq.apply_secondary_quality_ranking([r_low, r_unfetched, r_high])
    assert [r.image_url for r in ranked] == [
        "https://img.example.com/high.png",
        "https://img.example.com/timeout.png",
        "https://img.example.com/low.png",
    ]
