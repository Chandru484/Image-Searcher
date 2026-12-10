import os
from typing import List, Optional, Union
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models.product import SavedProduct
from app.models.tenant import Tenant
from app.auth.dependencies import get_current_tenant, require_permission, DEV_TENANT_ID


def _tenant_id_from_auth(auth):
    if isinstance(auth, dict):
        return (auth.get("tenant") or {}).get("id")
    return DEV_TENANT_ID
from app.schemas.image_schema import ProductSaveRequest, SavedProductResponse
from app.database.mongodb import (
    is_mongo_connected,
    save_product_to_mongo,
    get_saved_products_from_mongo,
    get_product_by_id_from_mongo,
    delete_product_from_mongo,
)

router = APIRouter(prefix="/api/products", tags=["Products"])

STORAGE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "storage", "selected_images"))
os.makedirs(STORAGE_DIR, exist_ok=True)


@router.post("/save", response_model=SavedProductResponse, status_code=status.HTTP_201_CREATED)
def save_product(
    payload: ProductSaveRequest,
    db: Session = Depends(get_db),
    auth=Depends(require_permission("catalogue:write")),
):
    """
    Save selected product image information, provider, license, and attribution to catalogue.
    Stored directly in MongoDB Image_Search collection when MongoDB is connected,
    with automatic SQLite fallback/dual-write.
    """
    tenant_id = _tenant_id_from_auth(auth)
    mongo_saved = None
    if is_mongo_connected():
        try:
            mongo_saved = save_product_to_mongo(payload.model_dump(), tenant_id=tenant_id)
        except Exception as e:
            # Fallback to SQLite if Mongo write fails
            pass

    # Save to SQLite (for local durability & test suite)
    db_product = SavedProduct(
        tenant_id=tenant_id,
        product_name=payload.product_name.strip(),
        brand=payload.brand.strip() if payload.brand else None,
        category=payload.category,
        image_url=payload.image_url.strip(),
        thumbnail_url=payload.thumbnail_url.strip() if payload.thumbnail_url else None,
        source=payload.source,
        source_url=payload.source_url.strip() if payload.source_url else None,
        license=payload.license,
        creator=payload.creator,
        match_type=payload.match_type,
        relevance=payload.relevance,
        is_unbranded=payload.is_unbranded or False,
        local_image_path=None,
    )
    db.add(db_product)
    db.commit()
    db.refresh(db_product)

    if mongo_saved:
        return mongo_saved
    return db_product


@router.get("/saved", response_model=List[SavedProductResponse])
def get_saved_products(
    skip: int = 0,
    limit: int = 100,
    category: Optional[str] = None,
    db: Session = Depends(get_db),
    auth=Depends(require_permission("catalogue:read")),
):
    """
    Retrieve all saved product catalogue entries, ordered by most recently added.
    Prioritizes MongoDB Image_Search collection when connected.
    """
    tenant_id = _tenant_id_from_auth(auth)
    if is_mongo_connected():
        try:
            mongo_products = get_saved_products_from_mongo(skip=skip, limit=limit, category=category, tenant_id=tenant_id)
            if mongo_products:
                return mongo_products
        except Exception:
            pass

    query = db.query(SavedProduct)
    if tenant_id:
        query = query.filter(SavedProduct.tenant_id == tenant_id)
    else:
        query = query.filter(SavedProduct.tenant_id.is_(None))
    if category and category.lower() != "all":
        query = query.filter(SavedProduct.category == category)
    products = query.order_by(SavedProduct.created_at.desc()).offset(skip).limit(limit).all()
    return products


@router.get("/{product_id}", response_model=SavedProductResponse)
def get_product_by_id(
    product_id: Union[str, int],
    db: Session = Depends(get_db),
    auth=Depends(require_permission("catalogue:read")),
):
    """
    Retrieve single product entry by ID (MongoDB string ID or SQLite integer ID).
    """
    tenant_id = _tenant_id_from_auth(auth)
    if is_mongo_connected():
        try:
            mongo_prod = get_product_by_id_from_mongo(str(product_id), tenant_id=tenant_id)
            if mongo_prod:
                return mongo_prod
        except Exception:
            pass

    try:
        int_id = int(product_id)
        query = db.query(SavedProduct).filter(SavedProduct.id == int_id)
        if tenant_id:
            query = query.filter(SavedProduct.tenant_id == tenant_id)
        else:
            query = query.filter(SavedProduct.tenant_id.is_(None))
        product = query.first()
        if product:
            return product
    except ValueError:
        pass

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Product with ID {product_id} not found in catalogue",
    )


@router.delete("/{product_id}", status_code=status.HTTP_200_OK)
def delete_product(
    product_id: Union[str, int],
    db: Session = Depends(get_db),
    auth=Depends(require_permission("catalogue:write")),
):
    """
    Remove saved product from catalogue (removes from both MongoDB and SQLite).
    """
    tenant_id = _tenant_id_from_auth(auth)
    deleted_any = False
    if is_mongo_connected():
        try:
            deleted_any = delete_product_from_mongo(str(product_id), tenant_id=tenant_id)
        except Exception:
            pass

    try:
        int_id = int(product_id)
        query = db.query(SavedProduct).filter(SavedProduct.id == int_id)
        if tenant_id:
            query = query.filter(SavedProduct.tenant_id == tenant_id)
        else:
            query = query.filter(SavedProduct.tenant_id.is_(None))
        product = query.first()
        if product:
            if product.local_image_path and os.path.exists(product.local_image_path):
                try:
                    os.remove(product.local_image_path)
                except OSError:
                    pass
            db.delete(product)
            db.commit()
            deleted_any = True
    except ValueError:
        pass

    if not deleted_any:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product with ID {product_id} not found in catalogue",
        )

    return {"status": "success", "message": f"Product {product_id} removed from catalogue"}
