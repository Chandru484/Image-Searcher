import os
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

from app.database.connection import Base, engine
from app.database.mongodb import (
    init_mongo_indexes,
    is_mongo_connected,
    MONGODB_COLLECTION_NAME,
    get_tenant_collection,
    migrate_saved_products_to_legacy_mongo,
)
from app.models.tenant import Tenant
from app.api.search import router as search_router
from app.api.products import router as products_router
from app.api.categories import router as categories_router
from app.api.images import router as images_router
from app.api.external import router as external_router
from app.schemas.image_schema import HealthResponse
from app.services.image_search_manager import ImageSearchManager

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("store_image_finder")

STORAGE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "storage", "selected_images")
)
os.makedirs(STORAGE_PATH, exist_ok=True)

search_manager = ImageSearchManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Validate production auth configuration
    if os.getenv("APP_ENV", "development").lower() == "production":
        if not os.getenv("API_KEY_HASH_SECRET", "").strip():
            raise RuntimeError("API_KEY_HASH_SECRET is required in production")
        if os.getenv("API_KEYS_ENABLED", "true").strip().lower() not in ("1", "true", "yes", "on"):
            raise RuntimeError("API_KEYS_ENABLED must be true in production")

    # Validate secret registry configuration (fail closed on invalid config)
    try:
        from app.auth.keys import _parse_registry, _current_generation
        _parse_registry()
        _current_generation()
        logger.info("Secret registry configuration validated")
    except Exception as e:
        logger.error(f"Invalid secret registry configuration: {e}")
        raise

    # Validate Tavily budget configuration
    try:
        int(os.getenv("MIN_FREE_RESULTS", "3"))
        int(os.getenv("TAVILY_MAX_CALLS_PER_SEARCH", "1"))
        int(os.getenv("TAVILY_MAX_CALLS_PER_BATCH", "5"))
    except ValueError:
        raise RuntimeError("Invalid Tavily budget configuration")

    # Initialize SQLite database schema
    logger.info("Initializing database tables...")
    Base.metadata.create_all(bind=engine)

    # Backfill api_keys.key_hash_version column for DBs created before Phase 1b.3.1
    try:
        from sqlalchemy import text, inspect
        insp = inspect(engine)
        if "api_keys" in insp.get_table_names():
            cols = [c["name"] for c in insp.get_columns("api_keys")]
            if "key_hash_version" not in cols:
                with engine.begin() as conn:
                    conn.execute(text("ALTER TABLE api_keys ADD COLUMN key_hash_version INTEGER"))
    except Exception as e:
        logger.warning(f"api_keys column migration failed: {e}")

    # Backfill columns added after older SQLite databases were created
    try:
        from sqlalchemy import text, inspect
        insp = inspect(engine)
        tables = insp.get_table_names()
        column_backfills = {"saved_products": {"tenant_id": "VARCHAR(36)"}}
        for table, columns in column_backfills.items():
            if table not in tables:
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for column, ddl in columns.items():
                if column not in existing:
                    with engine.begin() as conn:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                    logger.info(f"Backfilled missing column {table}.{column}")
        if "saved_products" in tables:
            with engine.begin() as conn:
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_saved_products_tenant_id ON saved_products (tenant_id)"))
    except Exception as e:
        logger.warning(f"saved_products column migration failed: {e}")

    # Ensure legacy tenant exists (for migration of pre-tenant products)
    LEGACY_TENANT_ID = "legacy-tenant"
    from app.database.connection import SessionLocal
    db = SessionLocal()
    try:
        if not db.query(Tenant).filter(Tenant.id == LEGACY_TENANT_ID).first():
            db.add(Tenant(id=LEGACY_TENANT_ID, name="Legacy Tenant", status="active"))
            db.commit()
    except Exception as e:
        logger.warning(f"Legacy tenant init failed: {e}")
    finally:
        db.close()

    if is_mongo_connected():
        logger.info(f"MongoDB detected: Initializing collection '{MONGODB_COLLECTION_NAME}'...")
        init_mongo_indexes()
        # Ensure legacy tenant doc exists
        try:
            coll = get_tenant_collection()
            if coll is not None and not coll.find_one({"id": LEGACY_TENANT_ID}):
                from datetime import datetime, timezone
                coll.insert_one({"id": LEGACY_TENANT_ID, "name": "Legacy Tenant", "status": "active", "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)})
        except Exception as e:
            logger.warning(f"Mongo legacy tenant init failed: {e}")
        # Idempotent migration of unowned saved products
        try:
            migrated = migrate_saved_products_to_legacy_mongo(LEGACY_TENANT_ID)
            logger.info(f"Migrated {migrated} legacy saved products in MongoDB")
        except Exception as e:
            logger.warning(f"Mongo migration failed: {e}")
    else:
        logger.info("MongoDB not connected at startup; continuing with SQLite.")
        # SQLite migration: assign legacy tenant to unowned products
        db = SessionLocal()
        try:
            from sqlalchemy import text
            db.execute(text("UPDATE saved_products SET tenant_id = :t WHERE tenant_id IS NULL"), {"t": LEGACY_TENANT_ID})
            db.commit()
        except Exception as e:
            logger.warning(f"SQLite migration failed: {e}")
            db.rollback()
        finally:
            db.close()

    logger.info("StoreImage Finder backend ready.")
    yield


app = FastAPI(
    title="StoreImage Finder API - Supermarket Image Search",
    description="""
### Tamil Nadu Departmental Store Image Search & Catalogue API

Open REST API for searching real, verified product images for departmental store inventory.

* **Capabilities**:
  * **Multilingual Recognition**: English, Tamil script (`தமிழ்`), and Tanglish (`nallennai`, `milagai podi`).
  * **Categorization & Brand Detection**: Automatically identifies brands like *Aavin*, *Idhayam*, *Aachi*, *Sakthi*, *Tata*.
  * **Unbranded Produce Mode**: Commodity produce filtering (`unbranded=true`) for fresh vegetables and loose commodities.
  * **MongoDB Caching**: Fast sub-millisecond retrieval from MongoDB collection `Image_Search`.
  * **Relevance Filter**: Minimum relevance threshold $\ge 0.70$ with zero null values.

* **Integration Endpoints**:
  * `GET /api/search` — Search product images.
  * `POST /api/search/batch` — Bulk inventory search for spreadsheets.
  * `POST /api/search/forward` — Search product and forward clean results to your external API/webhook.
  * `GET /swagger` or `GET /docs` — Interactive OpenAPI Swagger UI.
""",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# CORS configuration - explicit origins only; no unsafe wildcard+credentials default
_raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
allowed_origin_regex = None
if _raw_origins:
    allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()]
else:
    if os.getenv("APP_ENV", "development").lower() == "production":
        logger.warning("CORS: ALLOWED_ORIGINS not set in production; no origins will be allowed")
        allowed_origins = []
    else:
        # Dev default: the local frontend, on any port (Vite picks 5174+ when 5173 is busy).
        allowed_origins = []
        allowed_origin_regex = r"^http://(localhost|127\.0\.0\.1|\[::1\]):\d+$"

# Validate origins; drop malformed entries
_valid_origins = []
for _origin in allowed_origins:
    if _origin == "*":
        _valid_origins.append("*")
    elif _origin.startswith(("http://", "https://")):
        _valid_origins.append(_origin)
    else:
        logger.warning(f"CORS: invalid origin ignored: {_origin}")
allowed_origins = _valid_origins

# Disable credentials when wildcard is used (browsers reject credentialed wildcard)
_allow_credentials = "*" not in allowed_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=allowed_origin_regex,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Rate-limit 429 handler: standardized body + Retry-After header (RFC 001)
from fastapi.responses import JSONResponse  # noqa: E402
from app.services.rate_limiter import RateLimitExceeded  # noqa: E402


@app.exception_handler(RateLimitExceeded)
async def rate_limit_exceeded_handler(request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Rate limit exceeded", "retry_after": exc.retry_after},
        headers={"Retry-After": str(exc.retry_after)},
    )


# Mount local storage for permitted cached images
app.mount("/static/images", StaticFiles(directory=STORAGE_PATH), name="static_images")

# Register API Routers
app.include_router(search_router)
app.include_router(products_router)
app.include_router(categories_router)
app.include_router(images_router)
app.include_router(external_router)


@app.get("/swagger", include_in_schema=False)
def swagger_redirect():
    """Redirect /swagger to the interactive Swagger UI at /docs."""
    return RedirectResponse(url="/docs")


@app.get("/health", response_model=HealthResponse, tags=["System"])
def health_check():
    """Health status endpoint verifying system, database, and providers."""
    mongo_up = is_mongo_connected()
    provider_status = search_manager.get_provider_status()

    return HealthResponse(
        status="healthy",
        app_name=os.getenv("APP_NAME", "StoreImage Finder"),
        version="1.0.0",
        database="connected (MongoDB - collection: Image_Search)" if mongo_up else "connected (SQLite)",
        providers={
            "mongodb": f"connected (collection: {MONGODB_COLLECTION_NAME})" if mongo_up else "disconnected",
            "open_food_facts": "enabled" if provider_status.get("Open Food Facts", {}).get("enabled") else "disabled",
            "open_beauty_facts": "enabled" if provider_status.get("Open Beauty Facts", {}).get("enabled") else "disabled",
            "open_products_facts": "enabled" if provider_status.get("Open Products Facts", {}).get("enabled") else "disabled",
            "wikimedia_commons": "disabled",
            "openverse": "enabled" if provider_status.get("Openverse", {}).get("enabled") else "disabled",
            "tavily_images": "active" if provider_status.get("Tavily Images", {}).get("configured") else "standby (optional - not configured)",
        },
    )


@app.get("/", tags=["System"])
def root():
    return {
        "message": "Welcome to StoreImage Finder API",
        "docs": "/docs",
        "swagger": "/swagger",
        "health": "/health",
    }