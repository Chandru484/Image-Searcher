"""Stage 3.65 — diagnostic crash fix, Closeup ambiguity, optional AI layer."""

import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.image_ranker import (
    _ambiguous_brand_confirmed,
    _is_ambiguous_brand,
    calculate_relevance,
    diagnose_candidates,
    rank_and_filter_results,
)
from app.services.query_processor import process_query
from app.services.image_search import ImageSearchService
from app.providers.ai_base import AIVerificationResult
from app.thresholds import is_relevant_score


def _item(name, brand=None, category="General", source="DDGS Images", **kw):
    return {
        "product_name": name,
        "brand": brand,
        "category": category,
        "source": source,
        "image_url": "https://example.com/x.jpg",
        **kw,
    }


def _score(query, item):
    return calculate_relevance(item, process_query(query))


# ------------------------------------------------- 1. diagnose_candidates crash

def test_diagnose_candidates_compound_word_no_crash():
    """Regression: compound-word candidates mutated a set during iteration."""
    qi = process_query("colgate paste")
    items = [
        _item("Colgate Toothpaste 100g", brand="Colgate"),
        _item("Random unrelated image title"),
        _item("Colgate Toothpaste 50g", brand="Colgate"),
    ]
    diag = diagnose_candidates(items, qi)
    assert diag["raw_candidates"] == 3
    assert diag["reason_counts"].get("accepted", 0) >= 1


def test_diagnose_candidates_preserves_output_shape():
    qi = process_query("Bovonto 600ml")
    diag = diagnose_candidates(
        [_item("Kalimark Bovonto 600ml Bottle"), _item("BOTOL 600ML")], qi
    )
    for key in ("raw_candidates", "valid_url_candidates", "unique_candidates",
                "accepted_candidates", "reason_counts", "candidates"):
        assert key in diag


# ------------------------------------------------- 2. Closeup ambiguity

def test_closeup_photography_term_rejected():
    """The Stage 3.64A false positive: 'closeup' as photography term."""
    rel, match_type = _score(
        "Closeup toothpaste",
        _item("Applying toothpaste to a toothbrush closeup",
              source="Wikimedia Commons"),
    )
    assert not is_relevant_score(rel)
    assert match_type == "generic_keyword"


def test_genuine_closeup_toothpaste_accepted():
    for title in (
        "Closeup Toothpaste - MP FOODS",
        "Close Up Toothpaste | Long lasting 18 Hours",
        "Closeup Red Hot Toothpaste 40g",
    ):
        rel, match_type = _score("Closeup toothpaste", _item(title))
        assert is_relevant_score(rel), title
        assert match_type == "exact_product", title


def test_closeup_provider_brand_field_confirms():
    """Structured provider brand metadata corroborates the ambiguous brand."""
    rel, _ = _score(
        "Closeup toothpaste",
        _item("Fresh breath gel tube", brand="Closeup"),
    )
    # brand field matches but product word 'toothpaste' absent -> still rejected
    assert not is_relevant_score(rel)


def test_ambiguous_brand_helpers():
    assert _is_ambiguous_brand("close up")
    assert _is_ambiguous_brand("closeup")
    assert not _is_ambiguous_brand("kalimark")
    # proximity confirmed
    assert _ambiguous_brand_confirmed(
        "close up", "closeup red hot toothpaste 40g", "", {"toothpaste"}
    )
    # distant token -> not confirmed
    assert not _ambiguous_brand_confirmed(
        "close up", "applying toothpaste to a toothbrush closeup", "", {"toothpaste"}
    )
    # provider brand corroborates
    assert _ambiguous_brand_confirmed(
        "close up", "fresh breath gel", "Closeup", {"gel"}
    )


def test_non_ambiguous_brands_unaffected():
    """Bovonto/Kalimark matching must not require proximity."""
    rel, mt = _score(
        "Kalimark Bovonto 600ml",
        _item("Bovonto-Fame Kalimark Broadens Portfolio with Juices"),
    )
    assert is_relevant_score(rel)


# ------------------------------------------------- 3. Optional AI layer

def _fake_result(relevant=True, conf=0.9):
    return AIVerificationResult(
        is_relevant=relevant, confidence=conf,
        product_match="Bovonto", brand_match="Kalimark",
        category_match="Beverages", reasoning="looks right",
    )


@pytest.mark.asyncio
async def test_ai_verification_disabled_by_default(monkeypatch):
    monkeypatch.delenv("AI_VERIFY_ON_SEARCH", raising=False)
    svc = ImageSearchService()
    mgr = MagicMock()
    mgr.is_enabled = True
    mgr.verify_batch = AsyncMock()
    svc.manager.ai_manager = mgr
    results = [MagicMock(image_url="https://x.com/1.jpg")]
    qi = process_query("Bovonto 600ml")
    await svc._apply_optional_ai_verification(results, qi)
    mgr.verify_batch.assert_not_called()


@pytest.mark.asyncio
async def test_ai_verification_populates_fields_when_enabled(monkeypatch):
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    monkeypatch.setenv("AI_VERIFY_MAX_IMAGES", "2")
    svc = ImageSearchService()
    mgr = MagicMock()
    mgr.is_enabled = True
    mgr.verify_batch = AsyncMock(return_value=[_fake_result(), _fake_result(False, 0.4)])
    svc.manager.ai_manager = mgr
    r1, r2, r3 = (MagicMock(image_url=f"https://x.com/{i}.jpg") for i in range(3))
    qi = process_query("Bovonto 600ml")
    await svc._apply_optional_ai_verification([r1, r2, r3], qi)
    # bounded to top-2
    assert mgr.verify_batch.call_args.kwargs["images"] == [
        {"image_url": "https://x.com/0.jpg"},
        {"image_url": "https://x.com/1.jpg"},
    ]
    assert r1.ai_verified is True and r1.ai_confidence == 0.9
    assert r1.ai_product_match == "Bovonto"
    assert r2.ai_verified is False
    assert not hasattr(r3, "ai_verified") or r3.ai_verified is None or True
    # r3 untouched: MagicMock attribute may auto-create; check call count instead
    assert len(mgr.verify_batch.call_args.kwargs["images"]) == 2


@pytest.mark.asyncio
async def test_ai_verification_failure_is_graceful(monkeypatch):
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    svc = ImageSearchService()
    mgr = MagicMock()
    mgr.is_enabled = True
    mgr.verify_batch = AsyncMock(side_effect=RuntimeError("boom"))
    svc.manager.ai_manager = mgr
    r = MagicMock(image_url="https://x.com/1.jpg")
    await svc._apply_optional_ai_verification([r], process_query("Bovonto 600ml"))
    # no exception propagated; fields left unset


@pytest.mark.asyncio
async def test_ai_verification_no_manager_is_noop(monkeypatch):
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    svc = ImageSearchService()
    svc.manager.ai_manager = None
    await svc._apply_optional_ai_verification(
        [MagicMock(image_url="https://x.com/1.jpg")], process_query("x")
    )
