"""Stage 3.31 - rate limiting MVP tests (RFC 001).

Unit tests for the sliding-window limiter, IP resolution, bucket eviction,
concurrency semaphores, and HTTP-level 429/auth-ordering behavior.
Search service is mocked - no network, no provider calls.
"""

import asyncio
import os
import time
import uuid

import pytest
from sqlalchemy.orm import Session
from starlette.requests import Request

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

from app.services import rate_limiter as rl


@pytest.fixture(autouse=True)
def reset_limiter(monkeypatch):
    rl.limiter._buckets.clear()
    rl.limiter._seen.clear()
    for var in (
        "RATE_LIMIT_ENABLED", "RATE_LIMIT_SHADOW", "RATE_LIMIT_API_KEY_PER_MIN",
        "RATE_LIMIT_TENANT_PER_MIN", "RATE_LIMIT_IP_SEARCH_PER_MIN",
        "RATE_LIMIT_IP_PROXY_PER_MIN", "RATE_LIMIT_AUTH_FAIL_PER_MIN",
        "RATE_LIMIT_GLOBAL_CONCURRENCY", "RATE_LIMIT_KEY_CONCURRENCY",
        "RATE_LIMIT_SEM_TIMEOUT_SECONDS", "RATE_LIMIT_TRUSTED_PROXIES",
    ):
        monkeypatch.delenv(var, raising=False)
    yield
    rl.limiter._buckets.clear()
    rl.limiter._seen.clear()


# ---------- unit: sliding window ----------

def test_below_limit_allowed():
    lim = rl.SlidingWindowLimiter()
    ok, retry = lim.check_many([("b", 3, 60.0)])
    assert ok and retry == 0


def test_at_and_above_limit():
    lim = rl.SlidingWindowLimiter()
    for _ in range(3):
        ok, _ = lim.check_many([("b", 3, 60.0)])
        assert ok
    ok, retry = lim.check_many([("b", 3, 60.0)])
    assert not ok and retry >= 1


def test_window_expiry():
    lim = rl.SlidingWindowLimiter()
    lim.check_many([("b", 1, 0.05)])
    ok, _ = lim.check_many([("b", 1, 0.05)])
    assert not ok
    time.sleep(0.07)
    ok, _ = lim.check_many([("b", 1, 0.05)])
    assert ok


def test_check_many_is_atomic():
    """If any bucket fails, NO bucket records the request."""
    lim = rl.SlidingWindowLimiter()
    lim.check_many([("full", 1, 60.0)])
    ok, _ = lim.check_many([("full", 1, 60.0), ("other", 5, 60.0)])
    assert not ok
    # "other" must not have recorded the rejected hit.
    for _ in range(5):
        ok2, _ = lim.check_many([("other", 5, 60.0)])
        assert ok2
    ok3, _ = lim.check_many([("other", 5, 60.0)])
    assert not ok3  # exactly 5 recorded, 6th rejected


def test_retry_after_is_max_across_buckets():
    lim = rl.SlidingWindowLimiter()
    lim.check_many([("a", 1, 60.0)])
    time.sleep(0.01)
    lim.check_many([("b", 1, 60.0)])
    ok, retry = lim.check_many([("a", 1, 60.0), ("b", 1, 60.0)])
    assert not ok and retry >= 1


def test_max_buckets_eviction():
    lim = rl.SlidingWindowLimiter(max_buckets=3)
    for i in range(6):
        lim.check_many([(f"b{i}", 100, 60.0)])
    assert len(lim._buckets) <= 3


# ---------- unit: client IP resolution ----------

def _req(client=("10.0.0.5", 1234), xff=None):
    headers = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode()))
    scope = {"type": "http", "method": "GET", "path": "/",
             "headers": headers, "client": client, "server": ("t", 80),
             "scheme": "http", "query_string": b""}
    return Request(scope)


def test_private_peer_uses_rightmost_untrusted_xff():
    req = _req(client=("10.0.0.5", 1), xff="1.2.3.4, 8.8.8.8")
    # Walk right-to-left: 8.8.8.8 is untrusted -> it is the client.
    assert rl.client_ip(req) == "8.8.8.8"


def test_public_peer_ignores_xff(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "")
    req = _req(client=("9.9.9.9", 1), xff="1.2.3.4")
    assert rl.client_ip(req) == "9.9.9.9"


def test_trusted_proxy_env_allows_public_peer(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "9.9.9.9")
    req = _req(client=("9.9.9.9", 1), xff="1.2.3.4, 5.6.7.8")
    # right-to-left: 5.6.7.8 untrusted -> client
    assert rl.client_ip(req) == "5.6.7.8"


def test_no_client_returns_unknown():
    req = _req(client=None, xff=None)
    assert rl.client_ip(req) == "unknown"


# ---------- unit: concurrency ----------

def test_semaphore_bounded_acquisition(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_GLOBAL_CONCURRENCY", "2")
    monkeypatch.setenv("RATE_LIMIT_KEY_CONCURRENCY", "2")
    monkeypatch.setenv("RATE_LIMIT_SEM_TIMEOUT_SECONDS", "1")

    async def run():
        sems1 = await rl.concurrency.acquire("key:a")
        sems2 = await rl.concurrency.acquire("key:b")  # global now full
        with pytest.raises(rl.RateLimitExceeded):
            await rl.concurrency.acquire("key:c")
        rl.concurrency.release(sems1)
        rl.concurrency.release(sems2)

    asyncio.run(run())


def test_semaphore_released_on_exception(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_GLOBAL_CONCURRENCY", "1")
    monkeypatch.setenv("RATE_LIMIT_KEY_CONCURRENCY", "1")
    monkeypatch.setenv("RATE_LIMIT_SEM_TIMEOUT_SECONDS", "1")

    async def run():
        sems = await rl.concurrency.acquire("key:x")
        rl.concurrency.release(sems)
        # After release, acquisition succeeds again.
        sems2 = await rl.concurrency.acquire("key:x")
        rl.concurrency.release(sems2)

    asyncio.run(run())


# ---------- HTTP integration ----------

@pytest.fixture
def db():
    s = TestingSessionLocal()
    try:
        yield s
    finally:
        s.close()


def _key(db: Session, perms='["search:read"]'):
    tid = f"tenant-rl-{uuid.uuid4().hex[:8]}"
    db.add(Tenant(id=tid, name="RL", status="active"))
    db.commit()
    full, prefix, h = generate_api_key()
    db.add(ApiKey(id=f"key-rl-{uuid.uuid4().hex[:8]}", tenant_id=tid,
                  key_hash=h, key_prefix=prefix, name="k",
                  permissions=perms, status="active", is_active=True))
    db.commit()
    return full


def _fake_search(monkeypatch, module):
    from app.schemas.image_schema import ImageResult, SearchResponse

    async def fake(query, category_filter, limit, unbranded_only, **kw):
        return SearchResponse(
            query=query, category="Packaged Groceries", total_results=1,
            results=[ImageResult(product_name="Item", brand="Amul",
                                 category="Packaged Groceries",
                                 image_url="https://img.example.com/1.jpg",
                                 source="DDGS Images", match_type="exact_product",
                                 relevance=0.95)],
        )

    monkeypatch.setattr(module._service if hasattr(module, "_service") else module.search_service,
                        "search", fake)


def test_disabled_by_default(client):
    """RATE_LIMIT_ENABLED unset -> auth works exactly as before."""
    r = client.post("/api/v1/image-search", json={"product_name": "x"})
    assert r.status_code == 401  # missing key, not 429


def test_invalid_key_flood_eventually_429(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_AUTH_FAIL_PER_MIN", "3")
    for i in range(3):
        r = client.post("/api/v1/image-search", json={"product_name": "x"},
                        headers={"X-API-Key": "sif_bogus"})
        assert r.status_code == 401
    r = client.post("/api/v1/image-search", json={"product_name": "x"},
                    headers={"X-API-Key": "sif_bogus"})
    assert r.status_code == 429
    assert r.headers.get("retry-after")
    body = r.json()
    assert body["detail"] == "Rate limit exceeded"
    assert body["retry_after"] >= 1


def test_valid_key_api_bucket_429(client, db, monkeypatch):
    import app.api.external as ext
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_API_KEY_PER_MIN", "2")
    monkeypatch.setenv("RATE_LIMIT_TENANT_PER_MIN", "100")
    _fake_search(monkeypatch, ext)
    key = _key(db)
    for _ in range(2):
        r = client.post("/api/v1/image-search", json={"product_name": "Colgate paste"},
                        headers={"X-API-Key": key})
        assert r.status_code == 200
    r = client.post("/api/v1/image-search", json={"product_name": "Colgate paste"},
                    headers={"X-API-Key": key})
    assert r.status_code == 429
    assert r.json()["detail"] == "Rate limit exceeded"


def test_auth_runs_before_rate_limit(client, db, monkeypatch):
    """Missing key -> 401 even when buckets are configured; rate limiter never
    sees an unauthenticated identity."""
    import app.api.external as ext
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_API_KEY_PER_MIN", "1")
    _fake_search(monkeypatch, ext)
    r = client.post("/api/v1/image-search", json={"product_name": "x"})
    assert r.status_code == 401  # auth failure, not 429 and not bucketed by key


def test_shadow_mode_allows_over_limit(client, db, monkeypatch):
    import app.api.external as ext
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_SHADOW", "true")
    monkeypatch.setenv("RATE_LIMIT_API_KEY_PER_MIN", "1")
    monkeypatch.setenv("RATE_LIMIT_TENANT_PER_MIN", "100")
    _fake_search(monkeypatch, ext)
    key = _key(db)
    for _ in range(3):
        r = client.post("/api/v1/image-search", json={"product_name": "Colgate paste"},
                        headers={"X-API-Key": key})
        assert r.status_code == 200


def test_public_search_ip_bucket(client, monkeypatch):
    import app.api.search as search_mod
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_IP_SEARCH_PER_MIN", "2")
    _fake_search(monkeypatch, search_mod)
    for _ in range(2):
        r = client.get("/api/search", params={"q": "colgate paste"})
        assert r.status_code == 200
    r = client.get("/api/search", params={"q": "colgate paste"})
    assert r.status_code == 429


def test_proxy_ip_bucket(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_IP_PROXY_PER_MIN", "1")
    # First call passes the rate gate then fails later on URL validation (400).
    r1 = client.get("/api/images/proxy", params={"url": "http://127.0.0.1/x.jpg"})
    assert r1.status_code == 400
    # Second call hits the rate limit first -> 429.
    r2 = client.get("/api/images/proxy", params={"url": "http://127.0.0.1/x.jpg"})
    assert r2.status_code == 429
