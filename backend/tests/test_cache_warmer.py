"""Stage 3.63 — bulk cache warmer: skip/write/retry/resume semantics."""

import json

import pytest

import app.services.cache_warmer as cw
from app.services.cache_warmer import (
    WarmOutcome,
    read_product_list,
    warm_batch,
    warm_product,
)


def _img(name="Rice 5kg", url="https://example.com/rice.jpg", score_ok=True):
    return {
        "product_name": name,
        "brand": None,
        "category": "Packaged Groceries",
        "image_url": url,
        "source": "DDGS Images",
        "is_unbranded": True,
    }


class _FakeRanker:
    """Return canned ImageResult-like objects."""
    def __init__(self, items):
        self.items = items

    def __call__(self, raw_results, query_info, limit=5):
        class R:
            def __init__(self, d):
                self.__dict__.update(d)
            def model_dump(self):
                return dict(self.__dict__)
        return [R({**i, "relevance": 0.9, "match_type": "exact_product",
                   "thumbnail_url": i.get("image_url"), "source_url": "",
                   "license": "", "creator": "", "provenance": "other_web_source",
                   "usage_rights": "rights_unknown", "presentation_score": 0.5,
                   "presentation_flags": [], "white_background": "unknown",
                   "provenance_domain": "example.com", "provenance_evidence": "",
                   "usage_rights_evidence": "", "attribution_required": False})
                for i in self.items[:limit]]


@pytest.fixture
def mongo_and_ranking(monkeypatch):
    """Fake Mongo + deterministic ranking; providers return canned items."""
    store = {"doc": None, "saved": []}

    monkeypatch.setattr(cw, "is_mongo_connected", lambda: True)
    monkeypatch.setattr(
        cw, "find_cached_search",
        lambda **kw: store["doc"],
    )
    monkeypatch.setattr(
        cw, "filter_cached_images",
        lambda images, limit=5, query_info=None: list(images or [])[:limit],
    )
    monkeypatch.setattr(
        cw, "save_search_response_to_mongo",
        lambda payload: store["saved"].append(payload) or True,
    )
    monkeypatch.setattr(cw, "deduplicate_results", lambda x: x)
    monkeypatch.setattr(cw, "is_image_displayable", _async_true)
    return store


async def _async_true(*a, **kw):
    return True


def _patch_collect(monkeypatch, items):
    async def fake_collect(client, query, query_info, limit, provider, searxng_url):
        return list(items)
    monkeypatch.setattr(cw, "_collect_candidates", fake_collect)


def _patch_rank(monkeypatch, items):
    monkeypatch.setattr(cw, "rank_and_filter_results", _FakeRanker(items))


@pytest.mark.asyncio
async def test_skips_when_cache_sufficient(mongo_and_ranking, monkeypatch):
    mongo_and_ranking["doc"] = {"images": [_img() for _ in range(4)]}
    called = {"n": 0}

    async def fake_collect(*a, **kw):
        called["n"] += 1
        return []
    monkeypatch.setattr(cw, "_collect_candidates", fake_collect)

    out = await warm_product("rice", min_cached=3, verify_images=False)
    assert out.status == "skipped_sufficient"
    assert out.cached_before == 4
    assert called["n"] == 0          # cache hit -> zero provider calls
    assert mongo_and_ranking["saved"] == []


@pytest.mark.asyncio
async def test_writes_on_cache_miss(mongo_and_ranking, monkeypatch):
    _patch_collect(monkeypatch, [_img()])
    _patch_rank(monkeypatch, [_img()])
    out = await warm_product("rice 5kg", min_cached=1, verify_images=False)
    assert out.status == "written"
    assert out.saved is True
    assert len(mongo_and_ranking["saved"]) == 1
    payload = mongo_and_ranking["saved"][0]
    assert payload["normalized_query"] == "rice 5kg"
    assert payload["images"][0]["relevance"] == 0.9
    # provenance/rights metadata preserved through the save path
    assert payload["images"][0]["provenance"] == "other_web_source"
    assert payload["images"][0]["usage_rights"] == "rights_unknown"


@pytest.mark.asyncio
async def test_never_downgrades_existing_cache(mongo_and_ranking, monkeypatch):
    mongo_and_ranking["doc"] = {"images": [_img(url=f"https://e.com/{i}.jpg") for i in range(2)]}
    _patch_collect(monkeypatch, [_img()])
    _patch_rank(monkeypatch, [_img()])   # only 1 new accepted < 2 cached
    out = await warm_product("rice", min_cached=3, max_attempts=1, verify_images=False)
    assert out.status == "partial"
    assert out.saved is False
    assert mongo_and_ranking["saved"] == []


@pytest.mark.asyncio
async def test_improves_insufficient_cache(mongo_and_ranking, monkeypatch):
    mongo_and_ranking["doc"] = {"images": [_img(url="https://e.com/old.jpg")]}
    _patch_collect(monkeypatch, [_img(url=f"https://e.com/{i}.jpg") for i in range(3)])
    _patch_rank(monkeypatch, [_img(url=f"https://e.com/{i}.jpg") for i in range(3)])
    out = await warm_product("rice", min_cached=3, max_attempts=1, verify_images=False)
    assert out.status == "improved"
    assert out.saved is True


@pytest.mark.asyncio
async def test_zero_results_is_acceptable(mongo_and_ranking, monkeypatch):
    _patch_collect(monkeypatch, [])
    _patch_rank(monkeypatch, [])
    out = await warm_product("bovonto 600ml", min_cached=1, max_attempts=1, verify_images=False)
    assert out.status == "partial"
    assert out.accepted_new == 0
    assert out.saved is False


@pytest.mark.asyncio
async def test_mongodb_down_fails_cleanly(monkeypatch):
    monkeypatch.setattr(cw, "is_mongo_connected", lambda: False)
    out = await warm_product("rice")
    assert out.status == "failed"
    assert "mongodb" in out.error


def test_read_product_list_txt_and_csv(tmp_path):
    txt = tmp_path / "p.txt"
    txt.write_text("# comment\nBovonto 600ml\n\nAachi chilli powder\nBovonto 600ml\n", encoding="utf-8")
    assert read_product_list(str(txt)) == ["Bovonto 600ml", "Aachi chilli powder"]

    csvf = tmp_path / "p.csv"
    csvf.write_text("query,brand\nCloseup toothpaste,Closeup\nVim dishwash bar,Vim\n", encoding="utf-8")
    assert read_product_list(str(csvf)) == ["Closeup toothpaste", "Vim dishwash bar"]


@pytest.mark.asyncio
async def test_batch_resume_skips_completed(tmp_path, monkeypatch):
    mongo_and_ranking = {"doc": None, "saved": []}
    monkeypatch.setattr(cw, "is_mongo_connected", lambda: True)
    monkeypatch.setattr(cw, "find_cached_search", lambda **kw: None)
    monkeypatch.setattr(cw, "filter_cached_images", lambda i, limit=5, query_info=None: [])
    monkeypatch.setattr(cw, "save_search_response_to_mongo", lambda p: True)
    _patch_collect(monkeypatch, [_img()])
    _patch_rank(monkeypatch, [_img()])

    state = str(tmp_path / "state.json")
    # pre-seed state: 'rice' already done
    with open(state, "w") as fh:
        json.dump({"rice": {"status": "written"}}, fh)

    calls = []
    orig = cw.warm_product
    async def spy(q, **kw):
        calls.append(q)
        return await orig(q, **kw)
    monkeypatch.setattr(cw, "warm_product", spy)

    outcomes = await warm_batch(["rice", "garlic"], state_path=state,
                                min_cached=1, max_attempts=1, verify_images=False)
    assert calls == ["garlic"]           # 'rice' resumed-skipped
    assert len(outcomes) == 1
    saved = json.load(open(state))
    assert saved["garlic"]["status"] in ("written", "improved", "partial")
