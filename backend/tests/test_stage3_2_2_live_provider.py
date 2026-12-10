"""Stage 3.2.2 - opt-in live provider integration test.

This file is skipped by default so the ordinary test suite never contacts an
external search provider and never spends API credits.

To run it explicitly (opt-in, may use the network):

    $env:RUN_LIVE_PROVIDER_TESTS = "1"
    .venv\\Scripts\\python.exe -m pytest backend/tests/test_stage3_2_2_live_provider.py -q

Ordinary commands such as ``pytest backend/`` never run this test.
"""

import os

import pytest

RUN_LIVE = os.getenv("RUN_LIVE_PROVIDER_TESTS", "").strip().lower() in ("1", "true", "yes")

pytestmark = pytest.mark.skipif(
    not RUN_LIVE,
    reason="live provider test disabled; set RUN_LIVE_PROVIDER_TESTS=1 to run",
)


def test_live_anonymous_search(client):
    """Genuine live search through the public route (free providers only)."""
    response = client.get("/api/search", params={"q": "colgate paste", "limit": 3})
    assert response.status_code == 200
    body = response.json()
    assert "results" in body
