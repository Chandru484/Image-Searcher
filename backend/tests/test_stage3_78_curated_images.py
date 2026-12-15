"""Stage 3.78 — Curated image upload endpoint and cache-priority protection tests."""
import io
from unittest.mock import MagicMock

from PIL import Image

from app.api import images as images_api
from app.database import mongodb


def _sample_png() -> bytes:
    im = Image.new("RGB", (300, 300), (255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_curated_upload_requires_auth_when_enabled(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("API_KEYS_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setattr(images_api, "is_mongo_connected", lambda: False)
    resp = client.post(
        "/api/images/curated",
        data={"product_name": "Aachi Chilli Powder 100g"},
        files={"file": ("aachi.png", _sample_png(), "image/png")},
    )
    assert resp.status_code in (401, 403)


def test_curated_upload_stores_image_and_calls_mongo(client, tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("API_KEYS_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.setattr(images_api, "CURATED_STORAGE_DIR", tmp_path)
    monkeypatch.setattr(images_api, "is_mongo_connected", lambda: True)
    saved_payloads = []
    monkeypatch.setattr(
        images_api,
        "save_search_response_to_mongo",
        lambda payload: saved_payloads.append(payload) or True,
    )

    resp = client.post(
        "/api/images/curated",
        data={"product_name": "Bovonto 600ml", "brand": "Kalimark", "remove_background": "false"},
        files={"file": ("bovonto.png", _sample_png(), "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "stored"
    assert body["cached_in_mongo"] is True
    assert body["image"]["is_curated"] is True
    assert body["image"]["source"] == "Curated Upload"
    assert body["image"]["relevance"] == 1.0
    assert saved_payloads and saved_payloads[0]["is_curated"] is True


def test_curated_cache_cannot_be_overwritten_by_automatic_search(monkeypatch):
    existing_doc = {
        "normalized_query": "bovonto 600ml",
        "unbranded_only": False,
        "is_curated": True,
        "images": [
            {
                "product_name": "Bovonto 600ml",
                "image_url": "/static/images/curated_abc.png",
                "source": "Curated Upload",
                "relevance": 1.0,
                "is_curated": True,
            }
        ],
    }
    captured = {}

    fake_coll = MagicMock()
    fake_coll.find_one.return_value = existing_doc
    fake_coll.update_one.side_effect = lambda filt, upd, upsert=False: captured.update(upd["$set"])

    monkeypatch.setattr(mongodb, "get_image_search_collection", lambda: fake_coll)

    ok = mongodb.save_search_response_to_mongo({
        "query": "Bovonto 600ml",
        "normalized_query": "bovonto 600ml",
        "unbranded_only": False,
        "images": [
            {
                "product_name": "Bovonto 600ml DDGS",
                "image_url": "https://img.example.com/ddgs.jpg",
                "source": "DDGS Images",
                "match_type": "same_brand",
                "relevance": 0.84,
            }
        ],
    })
    assert ok is True
    assert captured["images"][0]["image_url"] == "/static/images/curated_abc.png"
    assert captured["images"][0]["is_curated"] is True
    assert captured["is_curated"] is True
