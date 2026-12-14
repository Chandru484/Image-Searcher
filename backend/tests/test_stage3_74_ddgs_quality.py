"""Stage 3.74 — DDGS production search quality.

Covers:
- Query understanding for the six production-problem queries
  (pears blue soap, nutrichoice biscuit, surf excel liquid,
  aachi chilli powder, bovonto 600ml, britannia good day 100g).
- Ambiguous "pears" brand binding (soap context required).
- DDGS multi-query variants: construction, dedupe, early stop,
  timeout/error semantics, and the titleless-candidate guard.
"""
import asyncio
from unittest.mock import AsyncMock

import pytest

import app.providers.ddgs as ddgs_mod
from app.providers.base import ProviderHTTPError, ProviderRateLimitError
from app.providers.ddgs import DDGSImageProvider
from app.services.query_processor import process_query


def _run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------- parsing

@pytest.mark.parametrize(
    "query,brand,category",
    [
        ("pears blue soap", "Pears", "Personal Care"),
        ("nutrichoice biscuit", "Britannia", "Beverages and Snacks"),
        ("surf excel liquid", "Surf Excel", "Household Products"),
        ("aachi chilli powder", "Aachi", "Packaged Groceries"),
        ("bovonto 600ml", "Bovonto", "Beverages and Snacks"),
        ("britannia good day 100g", "Britannia", "Beverages and Snacks"),
    ],
)
def test_six_queries_parse_brand_and_category(query, brand, category):
    qi = process_query(query)
    assert qi.brand == brand
    assert qi.category == category


def test_nutrichoice_variants_detect_britannia():
    for q in ("nutri choice biscuits", "nutri-choice biscuit"):
        qi = process_query(q)
        assert qi.brand == "Britannia"


def test_pears_ambiguous_brand_requires_product_context():
    # Bare "pears" is the fruit, not the soap brand.
    assert process_query("pears").brand is None
    # Category-consistent evidence re-binds the Pears brand.
    assert process_query("pears soap").brand == "Pears"
    assert process_query("pears blue soap").brand == "Pears"
    # A package size also counts as product context.
    assert process_query("pears 125g").brand == "Pears"


def test_pears_fruit_query_is_fresh_produce():
    qi = process_query("pears")
    assert qi.brand is None
    assert qi.is_fresh_produce is True
    assert qi.category == "Fruits and Vegetables"


# ------------------------------------------------------- query variants

def test_query_variants_branded_dedup_and_order(monkeypatch):
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "3")
    p = DDGSImageProvider(timeout=15.0)
    qi = process_query("surf excel liquid")
    primary = "surf excel liquid official product image white background"
    variants = p._query_variants(primary, qi, "surf excel liquid")
    assert variants[0] == primary
    assert "surf excel liquid" in variants
    assert "surf excel liquid packshot" in variants
    assert len(variants) == len(set(v.lower() for v in variants))
    assert len(variants) <= 3


def test_query_variants_unbranded(monkeypatch):
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "3")
    p = DDGSImageProvider(timeout=15.0)
    qi = process_query("basmati rice 5kg")
    primary = "basmati rice 5kg official product packshot white background"
    variants = p._query_variants(primary, qi, "basmati rice 5kg")
    assert variants[0] == primary
    assert any("product photo" in v for v in variants)


def test_query_variants_env_cap(monkeypatch):
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "1")
    p = DDGSImageProvider(timeout=15.0)
    qi = process_query("pears blue soap")
    primary = "pears blue soap official product image white background"
    assert p._query_variants(primary, qi, "pears blue soap") == [primary]


# ------------------------------------------------- multi-query behaviour

class FakeDDGS:
    """Per-query SERP plan: maps query string -> items or exception."""
    calls = []
    plan = {}

    def __init__(self, timeout=10, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def images(self, query, max_results=10, region="us-en", backend="auto", **kw):
        FakeDDGS.calls.append((backend, query))
        behavior = FakeDDGS.plan.get(query, "ok")
        if behavior == "error":
            raise RuntimeError("engine exploded")
        items = FakeDDGS.items_by_query.get(query, FakeDDGS.default_items)
        return iter(list(items))


def _ddgs_item(title, img="https://img.example.com/x.jpg", page="https://p.example.com"):
    return {"title": title, "image": img, "thumbnail": img, "url": page}


@pytest.fixture
def ddgs_env(monkeypatch):
    FakeDDGS.calls = []
    FakeDDGS.plan = {}
    FakeDDGS.default_items = []
    FakeDDGS.items_by_query = {}
    monkeypatch.setattr(ddgs_mod, "DDGS", FakeDDGS)
    monkeypatch.setenv("DDGS_BACKENDS", "bing")
    monkeypatch.setenv("DDGS_REGION", "us-en")
    monkeypatch.setenv("DDGS_MIN_INTERVAL", "0")
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "3")
    return DDGSImageProvider(timeout=15.0)


def test_junk_first_serp_rescued_by_variant(ddgs_env):
    """A bad primary SERP (all irrelevant) triggers the plain-query variant."""
    qi = process_query("surf excel liquid")
    primary = "surf excel liquid official product image white background"
    plain = "surf excel liquid"
    FakeDDGS.items_by_query = {
        primary: [_ddgs_item("cute kitten in garden", img=f"https://img.example.com/k{i}.jpg") for i in range(10)],
        plain: [_ddgs_item("Surf Excel Liquid Detergent 500ml", img=f"https://img.example.com/s{i}.jpg") for i in range(6)],
    }
    res = _run(ddgs_env.search(None, "surf excel liquid", qi, limit=5))
    queries = [q for _, q in FakeDDGS.calls]
    assert primary in queries and plain in queries
    names = [r["product_name"] for r in res]
    assert any("Surf Excel" in n for n in names)
    # Acceptable candidates are kept ahead of the irrelevant SERP tail when
    # the merged pool is trimmed to the result cap.
    assert all("Surf Excel" in n for n in names[:6])


def test_early_stop_when_enough_acceptable(ddgs_env):
    """A good primary SERP must not spend extra variant calls."""
    qi = process_query("aachi chilli powder")
    primary = "aachi chilli powder official product image white background"
    FakeDDGS.items_by_query = {
        primary: [
            _ddgs_item(f"Aachi Chilli Powder 100g pack {i}", img=f"https://img.example.com/a{i}.jpg")
            for i in range(8)
        ],
    }
    res = _run(ddgs_env.search(None, "aachi chilli powder", qi, limit=5))
    assert len(res) >= 6
    assert len(FakeDDGS.calls) == 1  # only the primary variant ran


def test_all_variants_empty_returns_empty(ddgs_env):
    qi = process_query("bovonto 600ml")
    res = _run(ddgs_env.search(None, "bovonto 600ml", qi, limit=5))
    assert res == []
    assert len(FakeDDGS.calls) == 3  # every configured variant was tried


def test_titleless_candidate_is_dropped(ddgs_env, monkeypatch):
    """A DDGS item with no title must not inherit the search query as its
    product name (that fabricated identity and auto-passed relevance)."""
    qi = process_query("pears blue soap")
    primary = "pears blue soap official product image white background"
    FakeDDGS.items_by_query = {
        primary: [
            {"title": "", "image": "https://img.example.com/notitle.jpg",
             "thumbnail": "https://img.example.com/notitle.jpg",
             "url": "https://p.example.com"},
            {"image": "https://img.example.com/notitle2.jpg",
             "url": "https://p.example.com"},
        ],
    }
    # Keep only one variant so the assertion is deterministic.
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "1")
    res = _run(ddgs_env.search(None, "pears blue soap", qi, limit=5))
    assert res == []


def test_provider_http_error_tries_next_variant(ddgs_env):
    """A hard failure on the primary variant does not sink the whole search."""
    qi = process_query("pears blue soap")
    primary = "pears blue soap official product image white background"
    plain = "pears blue soap"
    FakeDDGS.plan = {primary: "error"}
    FakeDDGS.items_by_query = {
        plain: [_ddgs_item("Pears Blue Soap 125g", img="https://img.example.com/p.jpg")],
    }
    res = _run(ddgs_env.search(None, "pears blue soap", qi, limit=5))
    assert any("Pears" in r["product_name"] for r in res)


def test_all_variants_failing_raises_provider_error(ddgs_env):
    qi = process_query("pears blue soap")

    orig_images = FakeDDGS.images

    def always_error(self, query, **kw):
        raise RuntimeError("engine exploded")

    FakeDDGS.images = always_error
    try:
        with pytest.raises(ProviderHTTPError):
            _run(ddgs_env.search(None, "pears blue soap", qi, limit=5))
    finally:
        FakeDDGS.images = orig_images
        FakeDDGS.items_by_query = {}
        FakeDDGS.plan = {}


def test_rate_limit_still_propagates(ddgs_env, monkeypatch):
    class FakeRateLimited:
        def __init__(self, timeout=10, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def images(self, query, **kw):
            raise RuntimeError("202 Ratelimit")

    monkeypatch.setattr(ddgs_mod, "DDGS", FakeRateLimited)
    monkeypatch.setattr(ddgs_mod.asyncio, "sleep", AsyncMock())
    p = DDGSImageProvider(timeout=5.0)
    p._min_interval = 0.0
    qi = process_query("pears blue soap")
    with pytest.raises(ProviderRateLimitError):
        _run(p.search(None, "pears blue soap", qi, limit=5))


def test_variant_cap_env_zero_falls_back_to_one(monkeypatch):
    monkeypatch.setenv("DDGS_MAX_QUERY_VARIANTS", "0")
    p = DDGSImageProvider(timeout=15.0)
    qi = process_query("pears blue soap")
    primary = "pears blue soap official product image white background"
    variants = p._query_variants(primary, qi, "pears blue soap")
    assert variants == [primary]
