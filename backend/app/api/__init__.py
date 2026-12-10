from app.api.search import router as search_router
from app.api.products import router as products_router
from app.api.categories import router as categories_router
from app.api.external import router as external_router

__all__ = ["search_router", "products_router", "categories_router", "external_router"]
