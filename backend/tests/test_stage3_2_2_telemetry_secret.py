"""Stage 3.2.2 - telemetry secret decoupling.

Telemetry query identifiers must be derived ONLY from TELEMETRY_HASH_SECRET.
They must never fall back to API_KEY_HASH_SECRET and must never use a
hardcoded fallback secret.
"""

import hashlib
import hmac
import inspect
import logging

import app.services.telemetry as telemetry_mod


def _expected(secret: str, query: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256
    ).hexdigest()[:16]


# ----------------------------------------- 1. Uses TELEMETRY_HASH_SECRET

def test_telemetry_identifier_uses_telemetry_hash_secret(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "telemetry-secret")
    assert telemetry_mod.query_fingerprint("colgate paste") == _expected(
        "telemetry-secret", "colgate paste"
    )


def test_changing_telemetry_secret_changes_identifier(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "secret-a")
    first = telemetry_mod.query_fingerprint("colgate paste")
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "secret-b")
    second = telemetry_mod.query_fingerprint("colgate paste")
    assert first and second and first != second


# ------------------------- 2. Independent from API_KEY_HASH_SECRET

def test_api_key_secret_does_not_change_identifier(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "telemetry-secret")
    monkeypatch.setenv("API_KEY_HASH_SECRET", "api-key-secret-1")
    first = telemetry_mod.query_fingerprint("colgate paste")
    monkeypatch.setenv("API_KEY_HASH_SECRET", "api-key-secret-2")
    second = telemetry_mod.query_fingerprint("colgate paste")
    assert first == second == _expected("telemetry-secret", "colgate paste")


def test_api_key_secret_alone_does_not_create_an_identifier(monkeypatch):
    # A configured API-key secret must not leak into telemetry.
    monkeypatch.delenv("TELEMETRY_HASH_SECRET", raising=False)
    monkeypatch.setenv("API_KEY_HASH_SECRET", "api-key-secret")
    assert telemetry_mod.query_fingerprint("colgate paste") is None


# --------------------------------- 3. Missing secret -> no identifier

def test_missing_telemetry_secret_produces_no_identifier(monkeypatch, caplog):
    monkeypatch.delenv("TELEMETRY_HASH_SECRET", raising=False)
    monkeypatch.setenv("API_KEY_HASH_SECRET", "api-key-secret")
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event("cache", query="colgate paste", status="miss")
    text = caplog.text
    assert "query_id" not in text
    assert '"query_length": 13' in text
    assert "colgate paste" not in text


def test_blank_telemetry_secret_produces_no_identifier(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "   ")
    assert telemetry_mod.query_fingerprint("colgate paste") is None


# ----------------------------------------- 4. No hardcoded fallback

def test_secret_source_has_no_fallback(monkeypatch):
    source = inspect.getsource(telemetry_mod._query_hash_secret)
    assert "TELEMETRY_HASH_SECRET" in source
    assert "API_KEY_HASH_SECRET" not in source
    # With nothing configured, no identifier can be derived at all.
    monkeypatch.delenv("TELEMETRY_HASH_SECRET", raising=False)
    assert telemetry_mod.query_fingerprint("colgate paste") is None


# ------------------------- 5. Query content never appears (EN/TA/Tanglish)

def test_query_text_is_not_logged_in_any_language(monkeypatch, caplog):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "telemetry-secret")
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event(
            "search_start",
            query="colgate paste",
            raw_query="nallennai",
            original_query="பால்",
            translated_query="Milk",
            category="Personal Care",
        )
    text = caplog.text
    for term in ("colgate paste", "nallennai", "பால்", "Milk"):
        assert term not in text, term
    # The longest query field length is still reported, and an id is present.
    assert '"query_length": 13' in text
    assert '"query_id"' in text


# ------------------------- 6. Secrets and DB details are not logged

def test_credentials_and_database_details_are_not_logged(caplog):
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event(
            "provider_result",
            provider="DDGS Images",
            api_key="sk-live-123456",
            authorization="Bearer topsecret",
            secret="hmac-secret",
            password="hunter2",
            token="tok-abc",
            cookie="session=xyz",
            credential="cred-1",
            database_url="postgres://user:pw@db.internal:5432/app",
            mongodb_uri="mongodb://user:pw@mongo.internal:27017",
            latency_ms=8.0,
        )
    text = caplog.text
    for leaked in (
        "sk-live-123456",
        "Bearer topsecret",
        "hmac-secret",
        "hunter2",
        "tok-abc",
        "session=xyz",
        "cred-1",
        "postgres://user:pw@db.internal:5432/app",
        "mongodb://user:pw@mongo.internal:27017",
    ):
        assert leaked not in text, leaked
    # Non-sensitive operational detail survives.
    assert "DDGS Images" in text
    assert '"latency_ms": 8.0' in text


# ------------------- P3: query-length handles missing / multiple fields

def test_query_length_handles_missing_and_multiple_fields(monkeypatch, caplog):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "telemetry-secret")

    # A missing query field reports no length.
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event("provider_result", provider="DDGS Images")
    assert "query_length" not in caplog.text
    assert "query_id" not in caplog.text

    caplog.clear()

    # Several query fields report the longest one, never zero.
    with caplog.at_level(logging.INFO, logger="store_image_finder.telemetry"):
        telemetry_mod.log_search_event(
            "search_start", query="ab", raw_query="abcdefgh", translated_query="abcd"
        )
    assert '"query_length": 8' in caplog.text
    assert '"query_id"' in caplog.text
