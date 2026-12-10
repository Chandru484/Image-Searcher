"""Lightweight structured telemetry for search decisions.

Events are written to the normal application log as one JSON object per line.
No external monitoring service is used.
Raw query text is not logged. A query length and, when an existing secret is
configured, a keyed non-reversible query identifier are logged instead.
"""

import hashlib
import hmac
import json
import logging
import os

logger = logging.getLogger("store_image_finder.telemetry")

# Field names that must never be logged, even if a caller passes them.
_SENSITIVE_MARKERS = (
    "authorization",
    "api_key",
    "apikey",
    "secret",
    "password",
    "token",
    "credential",
    "cookie",
    "database_url",
    "mongodb_uri",
)


def _query_hash_secret() -> str:
    """
    Use only the dedicated telemetry secret. Never fall back to an API-key
    secret, and never use a hardcoded value. Telemetry IDs must not change
    when an API key secret is rotated.
    """
    return os.getenv("TELEMETRY_HASH_SECRET", "").strip()


def query_fingerprint(query: str):
    """Return a short keyed hash of the query, or None without a secret."""
    secret = _query_hash_secret()
    if not secret or query is None:
        return None
    return hmac.new(
        secret.encode("utf-8"),
        str(query).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


QUERY_FIELDS = ("query", "raw_query", "original_query", "translated_query")


def _redact_query_fields(fields: dict) -> dict:
    """
    Drop raw query text and replace it with a length and an optional hashed id.
    The reported length is the longest query field, so a missing or repeated
    query field cannot report zero. A missing query field adds no length.
    """
    safe = {}
    longest = None
    seen_query = False
    for key, value in fields.items():
        lower = key.lower()
        if any(marker in lower for marker in _SENSITIVE_MARKERS):
            continue
        if lower in QUERY_FIELDS:
            text = "" if value is None else str(value)
            seen_query = True
            if longest is None or len(text) > len(longest):
                longest = text
            continue
        safe[key] = value
    if seen_query:
        text = longest or ""
        safe["query_length"] = len(text)
        fingerprint = query_fingerprint(text) if text else None
        if fingerprint:
            safe["query_id"] = fingerprint
    return safe


def query_label(query) -> str:
    """Return a privacy-safe log label for a query, never the query text."""
    text = "" if query is None else str(query)
    fingerprint = query_fingerprint(text)
    if fingerprint:
        return f"query#{fingerprint}"
    return f"query(len={len(text)})"


def sanitize_query_text(message, *queries) -> str:
    """
    Remove any occurrence of the given query text from a diagnostic message.

    Provider exceptions can embed the search term, often inside a request URL.
    Redact every occurrence so an error log cannot leak the original query
    while still preserving the rest of the operational detail.
    """
    text = "" if message is None else str(message)
    for query in queries:
        if query is None:
            continue
        query = str(query)
        if query:
            text = text.replace(query, "<query>")
    return text


def log_search_event(event: str, **fields) -> None:
    """Log one structured search event. Raw queries and secrets are dropped."""
    safe = _redact_query_fields(fields)

    try:
        payload = json.dumps({"event": event, **safe}, default=str, sort_keys=True)
    except Exception:
        payload = json.dumps({"event": event, "note": "unserializable fields"})

    try:
        logger.info("search_telemetry %s", payload)
    except Exception:
        # Telemetry must never break a search request.
        pass
