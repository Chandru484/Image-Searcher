"""Stage 3.2.2 - raw query text must never reach application logs.

These tests drive the search path with a provider that fails and embeds the
query in its error message. No network request is made. English, Tamil and
Tanglish queries are exercised at INFO and WARNING level.
"""

import logging
from unittest.mock import AsyncMock

import httpx
import pytest

import app.services.telemetry as telemetry_mod
from app.services.image_search_manager import ImageSearchManager, ProviderConfig
from app.services.query_processor import process_query


class _ErrorProvider:
    """A provider that always fails, embedding the query in the error text."""

    def __init__(self):
        self.calls = 0

    async def search(self, client, query, query_info, limit=5):
        self.calls += 1
        raise RuntimeError(
            f"upstream failure for '{query}' (translated '{query_info.translated_query}')"
        )


def _config(name, provider, priority=0):
    return ProviderConfig(
        name=name, provider=provider, timeout=5.0, enabled=True, priority=priority
    )


def _manager(configs):
    manager = ImageSearchManager.__new__(ImageSearchManager)
    manager.providers = configs
    manager.ai_manager = None
    return manager


@pytest.mark.parametrize("raw", ["colgate paste", "பால்", "nallennai"])
@pytest.mark.asyncio
async def test_search_path_logs_never_contain_query_text(raw, caplog, monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "log-test-secret")
    query_info = process_query(raw)

    secret_terms = {
        term
        for term in (
            raw,
            query_info.original_query,
            query_info.translated_query,
            query_info.normalized_query,
            query_info.raw_query,
        )
        if term
    }

    provider = _ErrorProvider()
    config = _config("DDGS Images", provider, priority=1)
    manager = _manager([config])

    with caplog.at_level(logging.INFO):
        await manager._search_batch(
            [config],
            AsyncMock(spec=httpx.AsyncClient),
            query_info.raw_query,
            query_info,
            limit=5,
        )

    text = caplog.text
    for term in secret_terms:
        assert term not in text, (raw, term)

    levels = {record.levelno for record in caplog.records}
    assert logging.INFO in levels
    assert logging.WARNING in levels
    # The failure itself is still reported by category, not by query.
    assert "DDGS Images" in text


@pytest.mark.asyncio
async def test_provider_error_is_sanitized_at_warning_level(caplog, monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "log-test-secret")
    query_info = process_query("colgate paste")

    provider = _ErrorProvider()
    config = _config("DDGS Images", provider, priority=1)
    manager = _manager([config])

    with caplog.at_level(logging.WARNING):
        await manager._search_batch(
            [config],
            AsyncMock(spec=httpx.AsyncClient),
            "colgate paste",
            query_info,
            limit=5,
        )

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings, "an expected warning was not emitted"
    for message in warnings:
        assert "colgate paste" not in message


def test_telemetry_labels_are_safe(caplog, monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SECRET", "log-test-secret")
    with caplog.at_level(logging.INFO):
        label = telemetry_mod.query_label("colgate paste")
    assert "colgate paste" not in label
    assert label.startswith("query#")
