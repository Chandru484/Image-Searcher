"""Stage 3.70B — bounded AI re-verification of MongoDB cached results."""
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.database.mongodb as mongo_mod
from app.providers.ai_base import AIVerificationResult
from app.services import ai_cache_verifier as acv
from app.services.query_processor import process_query


def _doc(images=None, **over):
    doc = {
        "_id": "507f1f77bcf86cd799439011",
        "query": "aachi chilli powder 100g",
        "normalized_query": "aachi chilli powder 100g",
        "unbranded_only": False,
        "category": "Beverages and Snacks",
        "brand": "Aachi",
        "images": images if images is not None else [
            {
                "product_name": "Aachi Chilli Powder 100g",
                "brand": "Aachi",
                "category": "Beverages and Snacks",
                "image_url": f"https://img.example.com/a{i}.jpg",
                "source": "DDGS Images",
                "relevance": 0.9,
                "match_type": "exact_product",
            }
            for i in range(4)
        ],
    }
    doc.update(over)
    return doc


def _manager(*verdicts):
    mgr = MagicMock()
    mgr.is_enabled = True
    async def _batch(images, query, category, brand=None):
        mgr.last_query = query
        return list(verdicts)[: len(images)] if verdicts else [
            AIVerificationResult(is_relevant=True, confidence=0.9) for _ in images
        ]
    mgr.verify_batch = AsyncMock(side_effect=_batch)
    return mgr


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    monkeypatch.setenv("AI_VERIFY_MAX_IMAGES", "3")
    monkeypatch.setenv("AI_VERIFY_TIMEOUT", "10")
    monkeypatch.setenv("AI_VERIFY_CACHE_TTL_DAYS", "30")
    acv._locks.clear()
    acv._inflight.clear()
    yield
    acv._locks.clear()
    acv._inflight.clear()


# ---------- identity / freshness ----------

def test_verification_identity_includes_brand_variant_size():
    qi = process_query("Aachi chilli powder 100g")
    ident = acv.verification_identity(qi)
    assert "aachi" in ident
    qi2 = process_query("Aachi chilli powder 200g")
    assert acv.verification_identity(qi) != acv.verification_identity(qi2)


def test_fresh_verdict_reused_stale_identity_reverified():
    qi = process_query("3 roses 100g")
    ident = acv.verification_identity(qi)
    fresh = {
        "ai_verified": True, "ai_confidence": 0.9,
        "ai_verification_key": ident, "ai_verified_at": time.time(),
    }
    assert acv.is_verification_fresh(fresh, ident)
    assert not acv.needs_verification(fresh, ident)

    wrong_key = dict(fresh, ai_verification_key="other|identity|x|y")
    assert acv.needs_verification(wrong_key, ident)

    expired = dict(fresh, ai_verified_at=time.time() - 40 * 86400)
    assert acv.needs_verification(expired, ident)

    missing = {"image_url": "https://x/y.jpg"}
    assert acv.needs_verification(missing, ident)


# ---------- eligibility / rejection ----------

def test_rejected_fresh_verdict_not_reverified_but_excluded():
    qi = process_query("3 roses 100g")
    ident = acv.verification_identity(qi)
    rejected = {
        "ai_verified": False, "ai_confidence": 0.9,
        "ai_verification_key": ident, "ai_verified_at": time.time(),
    }
    assert not acv.needs_verification(rejected, ident)  # not re-verified
    assert acv.is_ai_rejected(rejected)
    # Low-confidence negative does not reject (mirrors live 0.60 rule)
    weak = dict(rejected, ai_confidence=0.3)
    assert not acv.is_ai_rejected(weak)


def test_is_ai_rejected_accepts_models():
    from app.schemas.image_schema import ImageResult
    img = ImageResult(
        product_name="x", category="General", image_url="https://x/y.jpg",
        source="DDGS Images", match_type="exact_product", relevance=0.9,
        ai_verified=False, ai_confidence=0.8,
    )
    assert acv.is_ai_rejected(img)


# ---------- verification + persistence ----------

@pytest.mark.asyncio
async def test_missing_metadata_verified_and_persisted(monkeypatch):
    persisted = []
    monkeypatch.setattr(
        mongo_mod, "update_cached_image_ai_fields",
        lambda doc, url, fields: persisted.append((url, fields)) or True,
    )
    qi = process_query("Aachi chilli powder 100g")
    doc = _doc()
    mgr = _manager(
        AIVerificationResult(is_relevant=True, confidence=0.95, detected_size="100g"),
        AIVerificationResult(is_relevant=True, confidence=0.9),
        AIVerificationResult(is_relevant=True, confidence=0.88),
    )
    n = await acv.run_cached_ai_verification(doc, qi, mgr, doc_getter=lambda: doc)
    assert n == 3  # capped by AI_VERIFY_MAX_IMAGES
    assert mgr.verify_batch.await_count == 1
    assert len(persisted) == 3
    fields = persisted[0][1]
    assert fields["ai_verified"] is True
    assert fields["ai_verification_key"] == acv.verification_identity(qi)
    assert fields["ai_verified_at"] > 0
    # identity-aware query sent to provider
    assert "brand:" in mgr.last_query or "Aachi" in mgr.last_query


@pytest.mark.asyncio
async def test_infra_errors_never_persist(monkeypatch):
    persisted = []
    monkeypatch.setattr(
        mongo_mod, "update_cached_image_ai_fields",
        lambda doc, url, fields: persisted.append(url) or True,
    )
    qi = process_query("Aachi chilli powder 100g")
    doc = _doc()
    mgr = _manager(
        AIVerificationResult(is_relevant=False, confidence=0.0, infra_error=True, retry_after=60.0),
        None,
        AIVerificationResult(is_relevant=True, confidence=0.9),
    )
    n = await acv.run_cached_ai_verification(doc, qi, mgr, doc_getter=lambda: doc)
    assert n == 1
    assert len(persisted) == 1
    # infra-failed images remain eligible for a later attempt
    assert acv.needs_verification(doc["images"][0], acv.verification_identity(qi))
    assert not acv.needs_verification(doc["images"][2], acv.verification_identity(qi))


@pytest.mark.asyncio
async def test_concurrent_runs_do_not_duplicate_verification(monkeypatch):
    monkeypatch.setattr(
        mongo_mod, "update_cached_image_ai_fields",
        lambda doc, url, fields: True,
    )
    qi = process_query("Aachi chilli powder 100g")
    # Exactly AI_VERIFY_MAX_IMAGES images so the first run verifies all of
    # them and the second run finds nothing eligible under the lock.
    doc = _doc(_doc()["images"][:3])
    calls = []

    async def slow_batch(images, query, category, brand=None):
        calls.append(len(images))
        await asyncio.sleep(0.05)
        return [AIVerificationResult(is_relevant=True, confidence=0.9) for _ in images]

    mgr = MagicMock()
    mgr.is_enabled = True
    mgr.verify_batch = AsyncMock(side_effect=slow_batch)

    t1 = asyncio.create_task(
        acv.run_cached_ai_verification(doc, qi, mgr, doc_getter=lambda: doc)
    )
    t2 = asyncio.create_task(
        acv.run_cached_ai_verification(doc, qi, mgr, doc_getter=lambda: doc)
    )
    await asyncio.gather(t1, t2)
    # Second run re-checked under the lock and found fresh verdicts.
    assert mgr.verify_batch.await_count == 1
    assert calls == [3]


@pytest.mark.asyncio
async def test_disabled_and_unavailable_manager_noop(monkeypatch):
    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "false")
    qi = process_query("Aachi chilli powder 100g")
    mgr = _manager()
    assert await acv.run_cached_ai_verification(_doc(), qi, mgr) == 0
    assert mgr.verify_batch.await_count == 0
    assert acv.schedule_cached_ai_verification(_doc(), qi, mgr) is None

    monkeypatch.setenv("AI_VERIFY_ON_SEARCH", "true")
    mgr.is_enabled = False
    assert await acv.run_cached_ai_verification(_doc(), qi, mgr) == 0
    assert acv.schedule_cached_ai_verification(_doc(), qi, mgr) is None


@pytest.mark.asyncio
async def test_schedule_returns_task_and_tracks_inflight():
    qi = process_query("Aachi chilli powder 100g")
    doc = _doc()
    mgr = _manager()
    task = acv.schedule_cached_ai_verification(doc, qi, mgr, doc_getter=lambda: doc)
    assert isinstance(task, asyncio.Task)
    await task
    assert task not in acv._inflight


# ---------- mongo update isolation ----------

def test_update_cached_image_ai_fields_whitelist(monkeypatch):
    captured = {}

    class FakeColl:
        def update_one(self, flt, update):
            captured["flt"] = flt
            captured["update"] = update
            class R:
                modified_count = 1
            return R()

    monkeypatch.setattr(mongo_mod, "get_image_search_collection", lambda: FakeColl())
    ok = mongo_mod.update_cached_image_ai_fields(
        {"_id": "abc", "images": []},
        "https://img.example.com/a0.jpg",
        {
            "ai_verified": True,
            "ai_confidence": 0.9,
            "image_url": "https://evil.example.com/changed.jpg",  # not whitelisted
            "relevance": 0.01,  # not whitelisted
        },
    )
    assert ok is True
    set_fields = captured["update"]["$set"]
    assert set_fields["images.$.ai_verified"] is True
    assert set_fields["images.$.ai_confidence"] == 0.9
    assert "images.$.image_url" not in set_fields
    assert "images.$.relevance" not in set_fields
    assert captured["flt"]["images.image_url"] == "https://img.example.com/a0.jpg"


def test_update_cached_image_ai_fields_no_coll():
    # Without mongo the helper must fail soft, never raise.
    assert mongo_mod.update_cached_image_ai_fields({}, "u", {"ai_verified": True}) in (False, True)
