import os
import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_cors_wildcard_disables_credentials(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "*")
    # Re-import main to pick up env? main reads at import; instead test via direct module reload
    import importlib
    import app.main as main_mod
    importlib.reload(main_mod)
    client = TestClient(main_mod.app)
    resp = client.options("/health", headers={"Origin": "http://example.com", "Access-Control-Request-Method": "GET"})
    # With wildcard, credentials must not be allowed
    assert resp.headers.get("access-control-allow-credentials") != "true"


def test_cors_explicit_origin_allows_credentials(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:3000")
    import importlib
    import app.main as main_mod
    importlib.reload(main_mod)
    client = TestClient(main_mod.app)
    resp = client.options("/health", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert resp.headers.get("access-control-allow-credentials") == "true"


def test_health_does_not_expose_mongo_uri(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://secret:pass@host/db")
    import importlib
    import app.main as main_mod
    importlib.reload(main_mod)
    client = TestClient(main_mod.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.text
    assert "mongodb://" not in body
    assert "secret" not in body


def test_forward_rejects_loopback():
    client = TestClient(app)
    resp = client.post("/api/search/forward", json={"query": "x", "external_api_url": "http://127.0.0.1/hook"})
    assert resp.status_code == 400


def test_forward_rejects_metadata():
    client = TestClient(app)
    resp = client.post("/api/search/forward", json={"query": "x", "external_api_url": "http://169.254.169.254/latest/meta-data"})
    assert resp.status_code == 400


def test_forward_rejects_dns_failure(monkeypatch):
    import app.services.image_validator as iv
    orig = iv.is_allowed_domain
    def fake(url):
        # simulate DNS failure => not allowed
        return False
    monkeypatch.setattr("app.api.search.is_allowed_domain", fake)
    client = TestClient(app)
    resp = client.post("/api/search/forward", json={"query": "x", "external_api_url": "http://no-such-host.invalid/hook"})
    assert resp.status_code == 400
    monkeypatch.setattr("app.api.search.is_allowed_domain", orig)


def test_debug_providers_disabled_by_default():
    client = TestClient(app)
    resp = client.get("/api/search/debug/providers")
    assert resp.status_code == 404


def test_image_proxy_rejects_private():
    client = TestClient(app)
    resp = client.get("/api/images/proxy", params={"url": "http://127.0.0.1/img.jpg"})
    assert resp.status_code == 400


def test_image_proxy_fails_closed_dns(monkeypatch):
    import app.api.images as img_mod
    monkeypatch.setattr(img_mod, "is_allowed_domain", lambda url: False)
    client = TestClient(app)
    resp = client.get("/api/images/proxy", params={"url": "http://example.com/img.jpg"})
    assert resp.status_code == 400


def test_debug_providers_enabled(monkeypatch):
    monkeypatch.setenv("DEBUG_ENDPOINTS_ENABLED", "true")
    import importlib
    import app.api.search as search_mod
    importlib.reload(search_mod)
    # Rebuild app? search router already included; env read at call time likely
    from fastapi.testclient import TestClient
    from app.main import app as main_app
    client = TestClient(main_app)
    resp = client.get("/api/search/debug/providers")
    assert resp.status_code == 200


def test_image_proxy_redirect_bypass(monkeypatch):
    # is_allowed_domain returns True for first URL, False for redirect target
    import app.api.images as img_mod
    calls = {"n": 0}
    def fake(url):
        calls["n"] += 1
        # first call (initial) allowed, second (redirect) blocked
        return calls["n"] == 1
    monkeypatch.setattr(img_mod, "is_allowed_domain", fake)
    # monkeypatch httpx to return a redirect to private host
    import app.api.images as img_mod
    class FakeResp:
        status_code = 302
        headers = {"location": "http://127.0.0.1/secret.jpg"}
        content = b""
    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return None
        async def get(self, url, headers=None):
            return FakeResp()
    monkeypatch.setattr(img_mod.httpx, "AsyncClient", lambda **kw: FakeClient())
    client = TestClient(app) if False else None
    from fastapi.testclient import TestClient
    from app.main import app as main_app
    client = TestClient(main_app)
    resp = client.get("/api/images/proxy", params={"url": "http://example.com/img.jpg"})
    assert resp.status_code == 400


def test_forward_valid_public_mocked(monkeypatch):
    import app.api.search as search_mod
    from app.schemas.image_schema import SearchResponse

    async def fake_search(*a, **k):
        return SearchResponse(query="x", category="all", total_results=0, results=[])

    monkeypatch.setattr(search_mod, "search_product_images", fake_search)

    class FakeResp:
        status_code = 200
        def json(self):
            return {"ok": True}
        text = '{"ok": true}'

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return None
        async def post(self, url, json=None, headers=None):
            return FakeResp()

    monkeypatch.setattr(search_mod.httpx, "AsyncClient", lambda **kw: FakeClient())
    # ensure is_allowed_domain allows public
    monkeypatch.setattr(search_mod, "is_allowed_domain", lambda url: True)

    from fastapi.testclient import TestClient
    from app.main import app as main_app
    client = TestClient(main_app)
    resp = client.post("/api/search/forward", json={"query": "x", "external_api_url": "https://example.com/hook"})
    assert resp.status_code == 200
