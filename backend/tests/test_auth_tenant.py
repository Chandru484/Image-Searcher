import os
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

# Auth tests must enforce keys even when a local .env disables them for the dev UI.
os.environ["API_KEYS_ENABLED"] = "true"
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:1/"

from app.main import app
import conftest as _conftest
TestingSessionLocal = _conftest.TestingSessionLocal
from app.models.tenant import Tenant, ApiKey
from app.auth.keys import generate_api_key, hash_api_key

# Force SQLite mode in tests even if a real Mongo is available
import app.database.mongodb as _mongo_mod
import app.auth.dependencies as _auth_mod
import app.api.products as _prod_mod
_mongo_mod.is_mongo_connected = lambda: False
_auth_mod.is_mongo_connected = lambda: False
_prod_mod.is_mongo_connected = lambda: False


@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


import uuid as _uuid
def _make_tenant_and_key(db: Session, name="T"):
    tid = f"tenant-{name}-{_uuid.uuid4().hex[:8]}"
    db.add(Tenant(id=tid, name=name, status="active"))
    db.commit()
    full, prefix, h = generate_api_key()
    ak = ApiKey(id=f"key-{name}-{_uuid.uuid4().hex[:8]}", tenant_id=tid, key_hash=h, key_prefix=prefix, name="k", permissions='["*"]', status="active", is_active=True)
    db.add(ak)
    db.commit()
    return tid, full


def test_missing_key_rejected(client):
    r = client.post("/api/products/save", json={"product_name": "x", "category": "all", "image_url": "http://e.com/i.jpg", "source": "t"})
    assert r.status_code == 401


def test_invalid_key_rejected(client):
    r = client.post("/api/products/save", json={"product_name": "x", "category": "all", "image_url": "http://e.com/i.jpg", "source": "t"}, headers={"X-API-Key": "sif_invalid"})
    assert r.status_code == 401


def test_valid_key_accepted(client, db):
    tid, key = _make_tenant_and_key(db, "A")
    r = client.post("/api/products/save", json={"product_name": "x", "category": "all", "image_url": "http://e.com/i.jpg", "source": "t"}, headers={"X-API-Key": key})
    assert r.status_code == 201


def test_cross_tenant_isolation(client, db):
    tidA, keyA = _make_tenant_and_key(db, "A")
    tidB, keyB = _make_tenant_and_key(db, "B")
    r = client.post("/api/products/save", json={"product_name": "PA", "category": "all", "image_url": "http://e.com/a.jpg", "source": "t"}, headers={"X-API-Key": keyA})
    pid = r.json()["id"]
    assert client.get(f"/api/products/{pid}", headers={"X-API-Key": keyB}).status_code == 404
    assert client.delete(f"/api/products/{pid}", headers={"X-API-Key": keyB}).status_code == 404
    lst = client.get("/api/products/saved", headers={"X-API-Key": keyB}).json()
    assert all(p["id"] != pid for p in lst)


def test_anonymous_search_still_works(client, monkeypatch):
    # The search endpoint must stay accessible without an API key, and the
    # default test suite must not contact a live provider. Mock the search
    # service boundary while keeping the real endpoint auth behaviour.
    import app.api.search as search_api
    from app.schemas.image_schema import SearchResponse

    calls = []

    class FakeSearchService:
        async def search(self, *args, **kwargs):
            calls.append(kwargs)
            return SearchResponse(
                query="salt",
                original_query="salt",
                category="all",
                total_results=0,
                results=[],
            )

    monkeypatch.setattr(search_api, "search_service", FakeSearchService())
    monkeypatch.setattr(search_api, "is_mongo_connected", lambda: False)

    r = client.get("/api/search", params={"q": "salt"})
    # No API key is required for search, so the route must respond normally.
    assert r.status_code == 200
    assert calls, "the mocked search service must have been invoked"


def test_revoked_key_rejected(client, db):
    tid, key = _make_tenant_and_key(db, "R")
    # revoke
    ak = db.query(ApiKey).filter(ApiKey.tenant_id == tid).first()
    ak.status = "revoked"
    ak.is_active = False
    from datetime import datetime, timezone
    ak.revoked_at = datetime.now(timezone.utc)
    db.commit()
    r = client.post("/api/products/save", json={"product_name": "x", "category": "all", "image_url": "http://e.com/i.jpg", "source": "t"}, headers={"X-API-Key": key})
    assert r.status_code == 401
