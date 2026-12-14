"""Stage 3.72 — cached DDGS images must not be displaced by fact-only live results."""
from unittest.mock import MagicMock

import pytest

import app.database.mongodb as mongo_mod


def _img(url, source, relevance=0.9, **kw):
    d = {
        "product_name": "Surf Excel Liquid",
        "brand": "Surf Excel",
        "category": "Household Products",
        "image_url": url,
        "source": source,
        "match_type": "exact_product",
        "relevance": relevance,
        "is_unbranded": False,
    }
    d.update(kw)
    return d


class FakeColl:
    def __init__(self, existing=None):
        self.existing = existing
        self.saved = None

    def find_one(self, flt):
        return self.existing

    def update_one(self, flt, update, upsert=False):
        self.saved = update.get("$set", {})
        return MagicMock()


def _search_data(images, norm="surf excel liquid"):
    return {
        "query": "surf excel liquid",
        "normalized_query": norm,
        "unbranded_only": False,
        "brand": "Surf Excel",
        "category": "Household Products",
        "images": images,
    }


def _run(monkeypatch, existing, images):
    coll = FakeColl(existing)
    monkeypatch.setattr(mongo_mod, "get_image_search_collection", lambda: coll)
    ok = mongo_mod.save_search_response_to_mongo(_search_data(images))
    return ok, coll


def test_fact_only_live_result_preserves_cached_ddgs(monkeypatch):
    existing = {
        "normalized_query": "surf excel liquid",
        "unbranded_only": False,
        "images": [
            _img("https://ddgs1.jpg", "DDGS Images", provenance="established_retailer"),
            _img("https://ddgs2.jpg", "DDGS Images"),
        ],
    }
    new_images = [
        _img("https://off1.jpg", "Open Food Facts"),
        _img("https://opff.jpg", "Open Products Facts"),
    ]
    ok, coll = _run(monkeypatch, existing, new_images)
    assert ok is True
    urls = [i["image_url"] for i in coll.saved["images"]]
    # DDGS images first, fact images fill remaining slots
    assert urls == ["https://ddgs1.jpg", "https://ddgs2.jpg", "https://off1.jpg", "https://opff.jpg"]
    # provenance metadata on the preserved DDGS image retained
    assert coll.saved["images"][0].get("provenance") == "established_retailer"


def test_new_ddgs_result_overwrites_normally(monkeypatch):
    existing = {
        "normalized_query": "surf excel liquid",
        "unbranded_only": False,
        "images": [_img("https://old-ddgs.jpg", "DDGS Images")],
    }
    new_images = [
        _img("https://new-ddgs.jpg", "DDGS Images"),
        _img("https://off1.jpg", "Open Food Facts"),
    ]
    ok, coll = _run(monkeypatch, existing, new_images)
    assert ok is True
    urls = [i["image_url"] for i in coll.saved["images"]]
    assert urls == ["https://new-ddgs.jpg", "https://off1.jpg"]


def test_fact_only_existing_replaced_by_ddgs_live(monkeypatch):
    existing = {
        "normalized_query": "surf excel liquid",
        "unbranded_only": False,
        "images": [_img("https://off-old.jpg", "Open Food Facts")],
    }
    new_images = [_img("https://ddgs-new.jpg", "DDGS Images")]
    ok, coll = _run(monkeypatch, existing, new_images)
    urls = [i["image_url"] for i in coll.saved["images"]]
    assert urls == ["https://ddgs-new.jpg"]


def test_merge_dedups_and_caps_at_five(monkeypatch):
    existing = {
        "normalized_query": "surf excel liquid",
        "unbranded_only": False,
        "images": [_img(f"https://ddgs{i}.jpg", "DDGS Images") for i in range(4)],
    }
    new_images = [
        _img("https://ddgs0.jpg", "Open Food Facts"),   # dup of existing DDGS url? different source, same url
        _img("https://off1.jpg", "Open Food Facts"),
        _img("https://off2.jpg", "Open Food Facts"),
        _img("https://off3.jpg", "Open Food Facts"),
    ]
    ok, coll = _run(monkeypatch, existing, new_images)
    urls = [i["image_url"] for i in coll.saved["images"]]
    assert len(urls) == 5
    assert urls.count("https://ddgs0.jpg") == 1  # deduped
    assert urls[:4] == [f"https://ddgs{i}.jpg" for i in range(4)]


def test_no_existing_doc_saves_normally(monkeypatch):
    ok, coll = _run(monkeypatch, None, [_img("https://a.jpg", "DDGS Images")])
    assert ok is True
    assert [i["image_url"] for i in coll.saved["images"]] == ["https://a.jpg"]


def test_provider_mix_checked_at_still_written(monkeypatch):
    ok, coll = _run(monkeypatch, None, [_img("https://a.jpg", "DDGS Images")])
    assert ok is True
    assert coll.saved.get("provider_mix_checked_at") is not None
