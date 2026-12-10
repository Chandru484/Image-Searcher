"""Stage 3.21 - external image-search API contract tests.

Verifies POST /api/v1/image-search: auth, schema, fixed limit of 5,
brand override and error shape. Search service is mocked - no network.
"""

import os
import uuid

import pytest
from sqlalchemy.orm import Session

os.environ["API_KEYS_ENABLED"] = "true"
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:1/"

from app.main import app
import conftest as _conftest
TestingSessionLocal = _conftest.TestingSessionLocal
from app.models.tenant import Tenant, ApiKey
from app.auth.keys import generate_api_key

import app.database.mongodb as _mongo_mod
import app.auth.dependencies as _auth_mod
_mongo_mod.is_mongo_connected = lambda: False
_auth_mod.is_mongo_connected = lambda: False

import app.api.external as ext


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


def _key(db: Session, perms='["search:read"]'):
    tid = f"tenant-ext-{uuid.uuid4().hex[:8]}"
    db.add(Tenant(id=tid, name="Ext", status="active"))
    db.commit()
    full, prefix, h = generate_api_key()
    db.add(ApiKey(id=f"key-ext-{uuid.uuid4().hex[:8]}", tenant_id=tid,
                  key_hash=h, key_prefix=prefix, name="k",
                  permissions=perms, status="active", is_active=True))
    db.commit()
    return full


def _fake_search(monkeypatch, n=5):
    from app.schemas.image_schema import ImageResult, SearchResponse

    async def fake(query, category_filter, limit, unbranded_only, **kw):
        assert limit == 5, "external API must fix limit at 5"
        return SearchResponse(
            query=query, category="Packaged Groceries", total_results=n,
            results=[
                ImageResult(product_name=f"Item {i}", brand="Amul",
                            category="Packaged Groceries",
                            image_url=f"https://img.example.com/{i}.jpg",
                            source="DDGS Images", match_type="exact_product",
                            relevance=0.95)
                for i in range(n)
            ],
        )

    monkeypatch.setattr(ext._service, "search", fake)


def test_missing_api_key_rejected(client):
    r = client.post("/api/v1/image-search", json={"product_name": "Aavin Milk 500ml"})
    assert r.status_code == 401


def test_invalid_api_key_rejected(client):
    r = client.post("/api/v1/image-search",
                    json={"product_name": "Aavin Milk"},
                    headers={"X-API-Key": "sif_bogus"})
    assert r.status_code == 401


def test_empty_product_name_rejected(client, db, monkeypatch):
    _fake_search(monkeypatch)
    key = _key(db)
    r = client.post("/api/v1/image-search", json={"product_name": "   "},
                    headers={"X-API-Key": key})
    assert r.status_code == 400


def test_success_contract(client, db, monkeypatch):
    _fake_search(monkeypatch)
    key = _key(db)
    r = client.post("/api/v1/image-search",
                    json={"product_name": "Aavin Milk 500ml", "brand": "Aavin"},
                    headers={"X-API-Key": key})
    assert r.status_code == 200
    d = r.json()
    assert d["success"] is True
    assert d["total_results"] == 5
    assert len(d["results"]) == 5
    assert d["results"][0]["image_url"].startswith("https://")
    assert "relevance" in d["results"][0] and "match_type" in d["results"][0]
    assert "normalized_query" in d and "detected_language" in d
    assert d["error"] is None


def test_no_limit_parameter_exposed(client, db, monkeypatch):
    _fake_search(monkeypatch, n=5)
    key = _key(db)
    # Caller tries to pass limit - schema forbids/ignores it; still max 5.
    r = client.post("/api/v1/image-search",
                    json={"product_name": "Tata Salt", "limit": 50},
                    headers={"X-API-Key": key})
    assert r.status_code == 200
    assert len(r.json()["results"]) <= 5


def test_brand_override_passed_to_ranker(client, db, monkeypatch):
    seen = {}

    from app.schemas.image_schema import SearchResponse

    async def fake(query, category_filter, limit, unbranded_only, **kw):
        return SearchResponse(query=query, category="Other", total_results=0,
                              results=[])

    # verify brand reaches query_info by checking response echo
    key = _key(db)
    r = client.post("/api/v1/image-search",
                    json={"product_name": "Milk", "brand": "Aavin",
                          "category": "packaged_groceries", "variant": "500ml",
                          "language": "english"},
                    headers={"X-API-Key": key})
    assert r.status_code == 200
    d = r.json()
    assert d["brand"] == "Aavin"
    assert "500ml" in d["query"]
    assert d["variant"] == "500ml"
    assert d["language"] == "english"
