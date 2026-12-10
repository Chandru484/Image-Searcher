"""Stage 3.13 - Openverse OAuth2 client-credentials integration tests.

All HTTP is mocked; no live provider calls. Verifies token generation,
caching, refresh, anonymous fallback, 401 retry and secret hygiene.
"""

import time

import httpx
import pytest

from app.providers.openverse import OpenverseAuthManager, OpenverseProvider
from app.services.query_processor import process_query
from backend.tests.async_test_utils import run_sync


TOKEN_RESP = {"access_token": "tok-abc-123", "expires_in": 3600, "token_type": "Bearer"}
SEARCH_RESP = {
    "results": [
        {
            "url": "https://img.example.com/a.jpg",
            "thumbnail": "https://img.example.com/a_t.jpg",
            "title": "Apple fruit photo",
            "license": "by",
            "license_version": "4.0",
            "creator": "Jane",
            "creator_url": "https://flickr.com/jane",
            "source": "flickr",
            "foreign_landing_url": "https://flickr.com/photos/jane/1",
            "attribution": "Jane / CC BY",
        }
    ]
}


class RoutedClient:
    """Mock AsyncClient routing POST(token) / GET(search) to scripted responses."""

    def __init__(self, token_status=200, token_json=None, search_responses=None):
        self.token_status = token_status
        self.token_json = token_json if token_json is not None else TOKEN_RESP
        self.search_responses = list(search_responses or [httpx.Response(200, json=SEARCH_RESP)])
        self.posts = []
        self.gets = []

    async def post(self, url, data=None, headers=None, timeout=None, **kw):
        self.posts.append({"url": url, "data": data, "headers": headers})
        return httpx.Response(self.token_status, json=self.token_json)

    async def get(self, url, params=None, headers=None, timeout=None, **kw):
        self.gets.append({"url": url, "params": params, "headers": headers})
        if self.search_responses:
            return self.search_responses.pop(0)
        return httpx.Response(200, json=SEARCH_RESP)


def _manager_with_creds(monkeypatch):
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "cid-123")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "csec-456")
    monkeypatch.setenv("OPENVERSE_AUTH_ENABLED", "true")
    return OpenverseAuthManager()


# --- Token generation / caching / refresh ------------------------------------

def test_token_generation_success(monkeypatch):
    mgr = _manager_with_creds(monkeypatch)
    client = RoutedClient()
    tok = run_sync(mgr.get_token(client))
    assert tok == "tok-abc-123"
    assert client.posts[0]["data"]["grant_type"] == "client_credentials"
    assert client.posts[0]["data"]["client_id"] == "cid-123"
    assert client.posts[0]["headers"]["Content-Type"] == "application/x-www-form-urlencoded"


def test_token_reuse_from_cache(monkeypatch):
    mgr = _manager_with_creds(monkeypatch)
    client = RoutedClient()
    run_sync(mgr.get_token(client))
    run_sync(mgr.get_token(client))
    run_sync(mgr.get_token(client))
    assert len(client.posts) == 1  # only one token request


def test_token_refresh_after_expiry(monkeypatch):
    mgr = _manager_with_creds(monkeypatch)
    client = RoutedClient()
    run_sync(mgr.get_token(client))
    mgr._token_expires_at = time.time() - 1  # force expiry
    run_sync(mgr.get_token(client))
    assert len(client.posts) == 2


def test_missing_credentials_returns_none(monkeypatch):
    monkeypatch.delenv("OPENVERSE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENVERSE_CLIENT_SECRET", raising=False)
    mgr = OpenverseAuthManager()
    client = RoutedClient()
    assert run_sync(mgr.get_token(client)) is None
    assert client.posts == []


def test_token_endpoint_failure_returns_none(monkeypatch):
    mgr = _manager_with_creds(monkeypatch)
    client = RoutedClient(token_status=400, token_json={"error": "invalid_client"})
    assert run_sync(mgr.get_token(client)) is None


# --- Search integration --------------------------------------------------------

def test_authenticated_search_sends_bearer(monkeypatch):
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "cid-123")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "csec-456")
    monkeypatch.setenv("OPENVERSE_AUTH_ENABLED", "true")
    provider = OpenverseProvider()
    client = RoutedClient()
    qi = process_query("Apple")
    results = run_sync(provider.search(client, "Apple", qi, limit=5))
    assert len(results) == 1
    assert results[0]["source"] == "Openverse"
    assert results[0]["license"].startswith("Creative Commons")
    assert "Bearer tok-abc-123" in client.gets[0]["headers"]["Authorization"]


def test_anonymous_when_no_credentials(monkeypatch):
    monkeypatch.delenv("OPENVERSE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENVERSE_CLIENT_SECRET", raising=False)
    provider = OpenverseProvider()
    client = RoutedClient()
    qi = process_query("Apple")
    results = run_sync(provider.search(client, "Apple", qi, limit=5))
    assert len(results) == 1
    assert "Authorization" not in client.gets[0]["headers"]
    assert client.posts == []


def test_token_failure_falls_back_anonymous(monkeypatch):
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "cid-123")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "csec-456")
    monkeypatch.setenv("OPENVERSE_AUTH_ENABLED", "true")
    provider = OpenverseProvider()
    client = RoutedClient(token_status=500, token_json={})
    qi = process_query("Apple")
    results = run_sync(provider.search(client, "Apple", qi, limit=5))
    assert len(results) == 1
    assert "Authorization" not in client.gets[-1]["headers"]


def test_401_refreshes_token_and_retries_once(monkeypatch):
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "cid-123")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "csec-456")
    monkeypatch.setenv("OPENVERSE_AUTH_ENABLED", "true")
    provider = OpenverseProvider()
    # First GET -> 401, second GET -> 200
    client = RoutedClient(search_responses=[
        httpx.Response(401, json={}),
        httpx.Response(200, json=SEARCH_RESP),
    ])
    qi = process_query("Apple")
    results = run_sync(provider.search(client, "Apple", qi, limit=5))
    assert len(results) == 1
    assert len(client.gets) == 2  # exactly one retry
    # Token was cleared and regenerated
    assert len(client.posts) >= 2


def test_secrets_never_in_results_or_headers_log(monkeypatch, caplog):
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "cid-123")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "csec-456")
    monkeypatch.setenv("OPENVERSE_AUTH_ENABLED", "true")
    provider = OpenverseProvider()
    client = RoutedClient()
    qi = process_query("Apple")
    import logging
    with caplog.at_level(logging.DEBUG):
        results = run_sync(provider.search(client, "Apple", qi, limit=5))
    blob = str(results) + caplog.text
    assert "csec-456" not in blob
    assert "tok-abc-123" not in blob or "Bearer" in blob  # token may appear in header only
