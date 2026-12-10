import pytest
from unittest.mock import AsyncMock, Mock, MagicMock, patch
import asyncio
import httpx
import app.services.image_search_manager as mgr_mod
import os
os.environ.setdefault("AI_VERIFICATION_ENABLED", "false")
os.environ.setdefault("TAVILY_ENABLED", "false")
from app.services.query_processor import process_query
from app.services.image_search_manager import ImageSearchManager, ProviderConfig, MIN_FREE_RESULTS


def _make_client():
    return AsyncMock(spec=httpx.AsyncClient)


def _provider_config(name, provider, timeout=10.0, enabled=True, priority=0):
    cfg = Mock(spec=ProviderConfig)
    cfg.name = name
    cfg.provider = provider
    cfg.timeout = timeout
    cfg.enabled = enabled
    cfg.priority = priority
    return cfg


def _mock_provider(name, images, success=True, error=None):
    prov = MagicMock()
    prov.name = name
    prov.is_configured = True
    if not success and error is not None:
        prov.search = AsyncMock(side_effect=Exception(error))
    else:
        def search(client, query, query_info, limit=5):
            return images
        prov.search = AsyncMock(side_effect=search, return_value=images)
    return prov


def _ndb_manager_init_patch(self):
    configs = [
        ProviderConfig(name="DDGS Images", provider=MagicMock(name="DDGS Images", is_configured=True), timeout=10.0, enabled=True, priority=1),
        ProviderConfig(name="Open Food Facts", provider=MagicMock(name="Open Food Facts", is_configured=True), timeout=10.0, enabled=True, priority=2),
        ProviderConfig(name="Open Beauty Facts", provider=MagicMock(name="Open Beauty Facts", is_configured=True), timeout=10.0, enabled=True, priority=3),
        ProviderConfig(name="Open Products Facts", provider=MagicMock(name="Open Products Facts", is_configured=True), timeout=10.0, enabled=True, priority=4),
        ProviderConfig(name="Openverse", provider=MagicMock(name="Openverse", is_configured=True), timeout=15.0, enabled=True, priority=5),
        ProviderConfig(name="Tavily Images", provider=MagicMock(name="Tavily Images", is_configured=True), timeout=10.0, enabled=True, priority=6),
    ]
    self.providers = sorted(configs, key=lambda c: c.priority)
    self.ai_manager = None


def _relevant_patch(self, aggregated, query_info):
    return 0


@pytest.mark.asyncio
async def test_ddgs_executes_first():
    batch = AsyncMock(return_value=[])
    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch), \
         patch.object(ImageSearchManager, "_search_batch", batch):
        q = process_query("apple")
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        await mgr.search_all(_make_client(), q, q, limit=5)
    first_batch_config_names = [p.name for p in batch.call_args_list[0][1]["configs"]]
    assert "DDGS Images" in first_batch_config_names


@pytest.mark.asyncio
async def test_fresh_produce_falls_back_to_facts():
    q = process_query("thakkali")
    ddgs = _provider_config("DDGS Images", _mock_provider("DDGS Images", []))
    facts = _provider_config("Open Food Facts", _mock_provider("Open Food Facts", [{
        "image_url": "https://example.com/f.jpg",
        "product_name": "Tomato",
        "source": "Open Food Facts",
        "is_unbranded": True,
    }]))
    openverse = _provider_config("Openverse", _mock_provider("Openverse", []))

    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch):
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        mgr.providers = [ddgs, facts, openverse]
        results = await mgr.search_all(_make_client(), q, q, limit=5)
    assert len(results) >= 1
    assert facts.provider.search.called


@pytest.mark.asyncio
async def test_sufficient_ddgs_results_skip_fallback():
    q = process_query("thakkali")
    ddgs = _provider_config("DDGS Images", _mock_provider("DDGS Images", [{
        "image_url": f"https://example.com/{i}.jpg",
        "product_name": "Tomato",
        "source": "DDGS Images",
        "is_unbranded": True,
    } for i in range(5)]))
    facts = _provider_config("Open Food Facts", _mock_provider("Open Food Facts", []))
    openverse = _provider_config("Openverse", _mock_provider("Openverse", []))
    tavily = _provider_config("Tavily Images", _mock_provider("Tavily Images", []))

    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch):
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        mgr.providers = [ddgs, facts, openverse, tavily]
        with patch.object(ImageSearchManager, "_relevant_count", lambda self, a, qi: 5):
            results = await mgr.search_all(_make_client(), q, q, limit=5)
    assert len(results) >= 5
    assert not facts.provider.search.called
    assert not openverse.provider.search.called
    assert not tavily.provider.search.called


@pytest.mark.asyncio
async def test_provider_failure_does_not_discard_ddgs_results():
    q = process_query("thakkali")
    ddgs = _provider_config("DDGS Images", _mock_provider("DDGS Images", [{
        "image_url": "https://example.com/ddgs.jpg",
        "product_name": "Tomato",
        "source": "DDGS Images",
        "is_unbranded": True,
    }]))
    facts = _provider_config("Open Food Facts", _mock_provider("Open Food Facts", [], success=False, error="Network error"))
    openverse = _provider_config("Openverse", _mock_provider("Openverse", []))

    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch):
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        mgr.providers = [ddgs, facts, openverse]
        results = await mgr.search_all(_make_client(), q, q, limit=5)
    assert any(r.get("image_url") == "https://example.com/ddgs.jpg" for r in results)


@pytest.mark.asyncio
async def test_openverse_is_conditional():
    q = process_query("thakkali")
    ddgs = _provider_config("DDGS Images", _mock_provider("DDGS Images", [{
        "image_url": "https://example.com/ddgs.jpg",
        "product_name": "Tomato",
        "source": "DDGS Images",
        "is_unbranded": True,
    }]))
    facts = _provider_config("Open Food Facts", _mock_provider("Open Food Facts", []))
    openverse = _provider_config("Openverse", _mock_provider("Openverse", []))

    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch):
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        mgr.providers = [ddgs, facts, openverse]
        with patch.object(ImageSearchManager, "_relevant_count", lambda self, a, qi: 5):
            await mgr.search_all(_make_client(), q, q, limit=5)
    assert not openverse.provider.search.called


@pytest.mark.asyncio
async def test_tavily_runs_only_when_budget_available():
    q = process_query("thakkali")
    ddgs = _provider_config("DDGS Images", _mock_provider("DDGS Images", []))
    facts = _provider_config("Open Food Facts", _mock_provider("Open Food Facts", []))
    tavily = _provider_config("Tavily Images", _mock_provider("Tavily Images", [{
        "image_url": "https://example.com/tav.jpg",
        "product_name": "Tomato",
        "source": "Tavily Images",
    }]))

    budget = {"remaining": 1, "lock": asyncio.Lock(), "attempted": 0, "completed": 0}
    with patch.object(ImageSearchManager, "__init__", _ndb_manager_init_patch):
        mgr = ImageSearchManager.__new__(ImageSearchManager)
        _ndb_manager_init_patch(mgr)
        with patch.object(mgr_mod, "TAVILY_ENABLED", True):
            mgr.providers = [ddgs, facts, tavily]
            with patch.object(ImageSearchManager, "_relevant_count", lambda self, a, qi: 0):
                results = await mgr.search_all(_make_client(), q, q, limit=5, tavily_budget=budget)
        assert tavily.provider.search.called
        assert budget["remaining"] == 0
        assert any(r.get("source") == "Tavily Images" for r in results)
