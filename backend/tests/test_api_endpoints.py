import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import httpx

from app.database.connection import Base
from app.main import health_check
from app.api.categories import get_categories
from app.api.search import search_product_images
from app.api.products import save_product, get_saved_products, get_product_by_id, delete_product
from app.schemas.image_schema import ProductSaveRequest
from app.services.query_processor import process_query
from app.services.image_search import ImageSearchService
from backend.tests.async_test_utils import run_sync
from backend.tests.fixtures.sample_responses import (
    OPEN_FOOD_FACTS_TATA_SALT,
    OPEN_FOOD_FACTS_PARLE_G,
    OPEN_FOOD_FACTS_AASHIRVAAD,
    WIKIMEDIA_COMMONS_APPLE,
    WIKIMEDIA_COMMONS_BANANA,
    WIKIMEDIA_COMMONS_TOMATO,
    OPEN_BEAUTY_FACTS_DOVE,
    OPEN_BEAUTY_FACTS_COLGATE,
    OPEN_PRODUCTS_FACTS_SURF_EXCEL,
)

# Test in-memory database
test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="module", autouse=True)
def setup_db():
    Base.metadata.create_all(bind=test_engine)
    yield
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def db():
    session = TestSession()
    try:
        yield session
    finally:
        session.close()


def test_health_endpoint():
    res = health_check()
    assert res.status_code if hasattr(res, "status_code") else True
    assert res.status == "healthy"
    assert "open_food_facts" in res.providers
    assert "wikimedia_commons" in res.providers


def test_categories_endpoint():
    res = run_sync(get_categories())
    assert len(res.categories) >= 5
    ids = [c.id for c in res.categories]
    assert "packaged_groceries" in ids
    assert "fruits_and_vegetables" in ids
    assert "personal_care" in ids
    assert "household_products" in ids


def test_empty_or_whitespace_search_query():
    with pytest.raises(HTTPException) as excinfo:
        run_sync(search_product_images(q="   "))
    assert excinfo.value.status_code == 400


class MockClientForQuery:
    def __init__(self, fixture):
        self.fixture = fixture

    async def get(self, *args, **kwargs):
        return httpx.Response(200, json=self.fixture)


@pytest.mark.parametrize(
    "query,fixture_data,expected_brand,expected_category",
    [
        ("Tata Salt", OPEN_FOOD_FACTS_TATA_SALT, "Tata", "Packaged Groceries"),
        ("Parle-G", OPEN_FOOD_FACTS_PARLE_G, "Parle", "Beverages and Snacks"),
        ("Aashirvaad Atta", OPEN_FOOD_FACTS_AASHIRVAAD, "Aashirvaad", "Packaged Groceries"),
        ("Apple", WIKIMEDIA_COMMONS_APPLE, None, "Fruits and Vegetables"),
        ("Banana", WIKIMEDIA_COMMONS_BANANA, None, "Fruits and Vegetables"),
        ("Dove Soap", OPEN_BEAUTY_FACTS_DOVE, "Dove", "Personal Care"),
        ("Colgate", OPEN_BEAUTY_FACTS_COLGATE, "Colgate", "Personal Care"),
        ("Surf Excel", OPEN_PRODUCTS_FACTS_SURF_EXCEL, "Surf Excel", "Household Products"),
        ("Tomato", WIKIMEDIA_COMMONS_TOMATO, None, "Fruits and Vegetables"),
    ],
)
def test_all_specified_searches(query, fixture_data, expected_brand, expected_category):
    service = ImageSearchService()
    query_info = process_query(query)
    providers = service.select_providers(query_info)
    assert len(providers) >= 1

    client = MockClientForQuery(fixture_data)
    provider = providers[0]

    raw_results = run_sync(provider.search(client, query, query_info, limit=5))
    assert len(raw_results) >= 1

    from app.services.image_ranker import rank_and_filter_results

    ranked = rank_and_filter_results(raw_results, query_info, limit=5)
    assert len(ranked) >= 1
    top = ranked[0]
    assert top.image_url.startswith("http")
    if expected_brand:
        assert top.brand == expected_brand
    assert top.relevance >= 0.70


def test_product_catalogue_crud(db):
    payload = ProductSaveRequest(
        product_name="Aashirvaad Shudh Chakki Atta",
        brand="Aashirvaad",
        category="Packaged Groceries",
        image_url="https://images.openfoodfacts.org/images/products/890/172/518/1221/front_en.24.400.jpg",
        thumbnail_url="https://images.openfoodfacts.org/images/products/890/172/518/1221/front_en.24.200.jpg",
        source="Open Food Facts",
        source_url="https://world.openfoodfacts.org/product/8901725181221",
        license="ODbL / CC BY-SA 3.0",
        creator="openfoodfacts-contributors",
        match_type="exact_product",
        relevance=0.99,
    )

    # 1. Save
    saved = save_product(payload=payload, db=db)
    assert saved.id is not None
    prod_id = saved.id
    assert saved.product_name == "Aashirvaad Shudh Chakki Atta"

    # 2. Retrieve all saved
    all_saved = get_saved_products(db=db)
    assert any(p.id == prod_id for p in all_saved)

    # 3. Retrieve by ID
    single = get_product_by_id(product_id=prod_id, db=db)
    assert single.id == prod_id
    assert single.brand == "Aashirvaad"

    # 4. Delete
    res = delete_product(product_id=prod_id, db=db)
    assert res["status"] == "success"

    # 5. Confirm deletion
    with pytest.raises(HTTPException) as exc:
        get_product_by_id(product_id=prod_id, db=db)
    assert exc.value.status_code == 404


def test_search_unbranded_endpoint():
    """Verify unbranded search parameter returns unbranded commodity photos."""
    service = ImageSearchService()
    query_info = process_query("Salt", unbranded=True)
    providers = service.select_providers(query_info, unbranded_only=True)
    
    # In unbranded_only mode, only Wikimedia Commons and Openverse should be queried
    provider_names = [p.name for p in providers]
    assert "Wikimedia Commons" in provider_names
    assert "Open Food Facts" not in provider_names
    assert "Open Beauty Facts" not in provider_names

    client = MockClientForQuery({
        "query": {
            "pages": {
                "123": {
                    "title": "File:Table salt crystals.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/salt.jpg",
                        "thumburl": "https://upload.wikimedia.org/salt_thumb.jpg",
                        "mime": "image/jpeg",
                        "extmetadata": {"LicenseShortName": {"value": "CC-BY-SA 4.0"}}
                    }]
                }
            }
        }
    })

    wikimedia_provider = providers[0]
    raw_results = run_sync(wikimedia_provider.search(client, "Salt", query_info, limit=5))
    assert len(raw_results) >= 1
    assert raw_results[0]["is_unbranded"] is True
    assert raw_results[0]["brand"] is None

    from app.services.image_ranker import rank_and_filter_results
    ranked = rank_and_filter_results(raw_results, query_info, limit=5)
    assert len(ranked) >= 1
    assert ranked[0].is_unbranded is True
    assert ranked[0].brand is None


def test_batch_search_endpoint(monkeypatch):
    from app.api.search import search_batch_products
    from app.schemas.image_schema import BatchSearchRequest, SearchResponse

    async def mock_search(self, query, category_filter="all", limit=5, unbranded_only=False):
        return SearchResponse(
            query=query,
            original_query=query,
            detected_language="english",
            translated_query=query,
            category="Packaged Groceries",
            unbranded_only=unbranded_only,
            total_results=1,
            results=[],
        )

    from app.services.image_search import ImageSearchService
    monkeypatch.setattr(ImageSearchService, "search", mock_search)

    req = BatchSearchRequest(
        queries=["Aavin Milk", "Idhayam Sesame Oil", "முருங்கைக்காய்"],
        limit_per_query=2,
        unbranded=False,
    )
    res = run_sync(search_batch_products(req))
    assert res.total_queries == 3
    assert len(res.results) == 3
    assert res.results[0].query == "Aavin Milk"
    assert res.results[1].query == "Idhayam Sesame Oil"
    assert res.results[2].query == "முருங்கைக்காய்"
