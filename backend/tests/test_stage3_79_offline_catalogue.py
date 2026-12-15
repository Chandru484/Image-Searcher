"""Stage 3.79 — Offline catalogue builder CLI tests (dry-run, OCR matching, no Mongo writes)."""
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.schemas.image_schema import ImageResult, SearchResponse

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_offline_catalogue.py"
_SPEC = importlib.util.spec_from_file_location("build_offline_catalogue", _SCRIPT_PATH)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_check_ocr_text_match():
    assert _MOD.check_ocr_text_match("Brooke Bond 3Roses Dust Tea 100 g", "3 Roses", "100g")["passed"] is True
    assert _MOD.check_ocr_text_match("Red Label Tea 100g", "3 Roses", "100g")["brand_matched"] is False
    assert _MOD.check_ocr_text_match("3Roses Tea 250g", "3 Roses", "100g")["size_matched"] is False


@pytest.mark.asyncio
async def test_dry_run_never_touches_mongo(monkeypatch):
    fake_resp = SearchResponse(
        query="Bovonto 600ml",
        category="Beverages and Snacks",
        total_results=1,
        results=[
            ImageResult(
                product_name="Kalimark Bovonto 600ml",
                brand="Kalimark",
                category="Beverages and Snacks",
                image_url="https://img.example.com/bovonto.jpg",
                source="DDGS Images",
                match_type="same_brand",
                relevance=0.84,
            )
        ],
    )

    monkeypatch.setattr(_MOD.ImageSearchService, "search", AsyncMock(return_value=fake_resp))
    monkeypatch.setattr(_MOD, "apply_secondary_quality_ranking", AsyncMock(return_value=fake_resp.results))
    save_mock = AsyncMock()
    monkeypatch.setattr(_MOD, "save_search_response_to_mongo", save_mock)

    rows = await _MOD.build_catalogue(["Bovonto 600ml"], limit=5, dry_run=True, use_ocr=False)
    assert rows[0]["action"] == "would_write"
    assert rows[0]["count"] == 1
    save_mock.assert_not_called()
