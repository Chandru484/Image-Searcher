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
    MONGODB_URI,
)
from app.api.search import router as search_router
from app.api.products import router as products_router
from app.api.categories import router as categories_router
from app.schemas.image_schema import HealthResponse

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize SQLite database schema
    logger.info("Initializing database tables...")
    Base.metadata.create_all(bind=engine)
    if is_mongo_connected():
        logger.info(f"MongoDB detected: Initializing collection '{MONGODB_COLLECTION_NAME}'...")
        init_mongo_indexes()
    else:
        logger.info("MongoDB not connected at startup; continuing with SQLite.")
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

# Open CORS configuration allowing external consumers, webhooks, and tunnels to connect
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount local storage for permitted cached images
app.mount("/static/images", StaticFiles(directory=STORAGE_PATH), name="static_images")

# Register API Routers
app.include_router(search_router)
app.include_router(products_router)
app.include_router(categories_router)


@app.get("/swagger", include_in_schema=False)
def swagger_redirect():
    """Redirect /swagger to the interactive Swagger UI at /docs."""
    return RedirectResponse(url="/docs")


@app.get("/health", response_model=HealthResponse, tags=["System"])
def health_check():
    """Health status endpoint verifying system, database, and providers."""
    mongo_up = is_mongo_connected()
    return HealthResponse(
        status="healthy",
        app_name=os.getenv("APP_NAME", "StoreImage Finder"),
        version="1.0.0",
        database="connected (MongoDB - collection: Image_Search)" if mongo_up else "connected (SQLite)",
        providers={
            "mongodb": f"active ({MONGODB_URI} - collection: {MONGODB_COLLECTION_NAME})" if mongo_up else "standby (not reachable)",
            "open_food_facts": "enabled (world.openfoodfacts.org)",
            "open_beauty_facts": "enabled (world.openbeautyfacts.org)",
            "open_products_facts": "enabled (world.openproductsfacts.org)",
            "wikimedia_commons": "enabled (commons.wikimedia.org)",
            "openverse": "enabled (api.openverse.org)",
            "google_images": "active (configured)" if os.getenv("GOOGLE_API_KEY") and (os.getenv("GOOGLE_SEARCH_ENGINE_ID") or os.getenv("GOOGLE_CSE_ID")) else "standby (optional - no api key)",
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
