import os
import re
import logging
from typing import Optional, List, Dict, Any, Union
from datetime import datetime
from bson import ObjectId
from pymongo import MongoClient, UpdateOne
from pymongo.collection import Collection
from pymongo.database import Database

logger = logging.getLogger("store_image_finder.mongodb")

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DATABASE", "image_search_db")
MONGODB_COLLECTION_NAME = os.getenv("MONGODB_COLLECTION", "Image_Search")
MIN_RELEVANCE_THRESHOLD = float(os.getenv("MIN_RELEVANCE_THRESHOLD", "0.70"))

_mongo_client: Optional[MongoClient] = None


def get_mongo_client() -> Optional[MongoClient]:
    global _mongo_client
    if _mongo_client is None:
        try:
            _mongo_client = MongoClient(
                MONGODB_URI,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
            )
            _mongo_client.admin.command("ping")
            logger.info("Connected successfully to MongoDB")
        except Exception as e:
            logger.warning(f"Could not connect to MongoDB: {e}")
            _mongo_client = None
    return _mongo_client


def is_mongo_connected() -> bool:
    try:
        client = get_mongo_client()
        if client:
            client.admin.command("ping")
            return True
    except Exception:
        pass
    return False


def get_image_search_collection() -> Optional[Collection]:
    client = get_mongo_client()
    if client is not None:
        try:
            db: Database = client[MONGODB_DB_NAME]
            coll: Collection = db[MONGODB_COLLECTION_NAME]
            return coll
        except Exception as e:
            logger.error(f"Error accessing collection {MONGODB_COLLECTION_NAME}: {e}")
    return None


def clean_mongo_doc(data: dict) -> dict:
    """
    Remove all fields that are None, null, empty string, or whitespace.
    Never store null or empty values in MongoDB.
    """
    cleaned = {}
    for k, v in data.items():
        if v is None:
            continue
        if isinstance(v, str):
            trimmed = v.strip()
            if not trimmed:
                continue
            cleaned[k] = trimmed
        elif isinstance(v, list):
            cleaned_list = []
            for elem in v:
                if isinstance(elem, dict):
                    c_elem = clean_mongo_doc(elem)
                    if c_elem:
                        cleaned_list.append(c_elem)
                elif elem is not None:
                    cleaned_list.append(elem)
            if cleaned_list:
                cleaned[k] = cleaned_list
        else:
            cleaned[k] = v
    return cleaned


def is_relevant_image(item: dict) -> bool:
    """
    Return True only if the image result meets strict relevance criteria.
    Filters out low relevance scores and generic fallbacks.
    """
    try:
        rel = float(item.get("relevance", 0.0))
    except (TypeError, ValueError):
        rel = 0.0

    match_type = str(item.get("match_type", ""))

    if rel < MIN_RELEVANCE_THRESHOLD:
        return False

    if match_type == "generic_keyword" and rel < 0.75:
        return False

    return True


def init_mongo_indexes():
    """Ensure indexes exist for query cache lookup and deduplication."""
    coll = get_image_search_collection()
    if coll is not None:
        try:
            coll.create_index([("normalized_query", 1), ("unbranded_only", 1)], unique=True, sparse=True)
            coll.create_index("query")
            coll.create_index("category")
            coll.create_index("brand")
            coll.create_index("created_at")
            logger.info(f"MongoDB indexes initialized on '{MONGODB_DB_NAME}.{MONGODB_COLLECTION_NAME}'")
        except Exception as e:
            logger.warning(f"Notice: MongoDB index setup: {e}")


def serialize_mongo_doc(doc: dict) -> dict:
    """Format MongoDB document so _id is exposed as string 'id' for API responses."""
    if not doc:
        return {}
    res = dict(doc)
    if "_id" in res:
        res["id"] = str(res["_id"])
        del res["_id"]
    return res


def find_cached_search(
    query: str,
    normalized_query: str,
    unbranded_only: bool = False,
) -> Optional[dict]:
    """
    Retrieve previously stored search results for a product directly from MongoDB.
    Checks normalized query, original query, and translated query.
    """
    coll = get_image_search_collection()
    if coll is None:
        return None

    clean_q = query.strip()
    norm_q = normalized_query.strip().lower()

    filter_query = {
        "$and": [
            {
                "$or": [
                    {"normalized_query": norm_q},
                    {"query": {"$regex": f"^{re.escape(clean_q)}$", "$options": "i"}},
                    {"translated_query": {"$regex": f"^{re.escape(clean_q)}$", "$options": "i"}},
                ]
            },
            {"unbranded_only": unbranded_only},
        ]
    }

    try:
        doc = coll.find_one(filter_query)
        if doc and doc.get("images"):
            logger.info(f"[MongoDB Cache HIT] Retrieved '{clean_q}' directly from MongoDB ({len(doc['images'])} images)")
            return doc
    except Exception as e:
        logger.warning(f"Notice on MongoDB cache lookup: {e}")

    return None


def save_search_response_to_mongo(search_data: dict) -> bool:
    """
    Store the response with all verified images (up to 5) as a single document in
    the Image_Search collection.
    - Omit any null/None/empty fields.
    - Only store images meeting relevance threshold (>= 0.70).
    """
    coll = get_image_search_collection()
    if coll is None:
        return False

    raw_images = search_data.get("images", []) or []
    cleaned_images = []

    for img in raw_images:
        img_dict = img if isinstance(img, dict) else (img.model_dump() if hasattr(img, "model_dump") else dict(img))
        if not is_relevant_image(img_dict):
            continue

        raw_img_doc = {
            "product_name": img_dict.get("product_name"),
            "brand": img_dict.get("brand"),
            "category": img_dict.get("category"),
            "image_url": img_dict.get("image_url"),
            "thumbnail_url": img_dict.get("thumbnail_url"),
            "source": img_dict.get("source"),
            "source_url": img_dict.get("source_url"),
            "license": img_dict.get("license"),
            "creator": img_dict.get("creator"),
            "match_type": img_dict.get("match_type"),
            "relevance": img_dict.get("relevance"),
            "is_unbranded": bool(img_dict.get("is_unbranded", False)),
        }
        clean_img = clean_mongo_doc(raw_img_doc)
        if clean_img.get("image_url"):
            cleaned_images.append(clean_img)

    if not cleaned_images:
        return False

    # Store up to 5 verified relevant images
    cleaned_images = cleaned_images[:5]

    norm_q = search_data.get("normalized_query", "").strip().lower()
    unbranded = bool(search_data.get("unbranded_only", False))

    raw_doc = {
        "query": search_data.get("query"),
        "normalized_query": norm_q,
        "original_query": search_data.get("original_query"),
        "translated_query": search_data.get("translated_query"),
        "brand": search_data.get("brand"),
        "category": search_data.get("category"),
        "detected_language": search_data.get("detected_language"),
        "unbranded_only": unbranded,
        "total_results": len(cleaned_images),
        "images": cleaned_images,
        "updated_at": datetime.utcnow(),
    }
    doc = clean_mongo_doc(raw_doc)

    try:
        coll.update_one(
            {"normalized_query": norm_q, "unbranded_only": unbranded},
            {"$set": doc, "$setOnInsert": {"created_at": datetime.utcnow()}},
            upsert=True,
        )
        logger.info(f"Stored {len(cleaned_images)} images for '{search_data.get('query')}' in MongoDB Image_Search collection")
        return True
    except Exception as e:
        logger.warning(f"Error saving search response to MongoDB: {e}")
        return False


def save_product_to_mongo(payload: dict) -> dict:
    """Save an individual product to MongoDB."""
    coll = get_image_search_collection()
    if coll is None:
        return {}

    raw_doc = {
        "product_name": payload.get("product_name"),
        "brand": payload.get("brand"),
        "category": payload.get("category", "Other"),
        "image_url": payload.get("image_url"),
        "thumbnail_url": payload.get("thumbnail_url"),
        "source": payload.get("source", "Unknown"),
        "source_url": payload.get("source_url"),
        "license": payload.get("license"),
        "creator": payload.get("creator"),
        "match_type": payload.get("match_type"),
        "relevance": payload.get("relevance", 1.0),
        "is_unbranded": bool(payload.get("is_unbranded", False)),
        "local_image_path": payload.get("local_image_path"),
        "updated_at": datetime.utcnow(),
    }
    doc = clean_mongo_doc(raw_doc)
    image_url = doc.get("image_url")
    if not image_url:
        return {}

    res = coll.find_one_and_update(
        {"image_url": image_url},
        {"$set": doc, "$setOnInsert": {"created_at": datetime.utcnow()}},
        upsert=True,
        return_document=True,
    )
    return serialize_mongo_doc(res)


def get_saved_products_from_mongo(
    skip: int = 0,
    limit: int = 100,
    category: Optional[str] = None,
) -> List[dict]:
    """Retrieve saved products or queries from MongoDB."""
    coll = get_image_search_collection()
    if coll is None:
        return []

    filter_query = {}
    if category and category.lower() != "all":
        filter_query["category"] = category

    cursor = coll.find(filter_query).sort("created_at", -1).skip(skip).limit(limit)
    out = []
    for doc in cursor:
        d = serialize_mongo_doc(doc)
        # If it's a response document with an 'images' list, flatten primary image or return doc
        out.append(d)
    return out


def get_product_by_id_from_mongo(product_id: str) -> Optional[dict]:
    """Retrieve by MongoDB ObjectId string."""
    coll = get_image_search_collection()
    if coll is None:
        return None

    try:
        obj_id = ObjectId(product_id)
        doc = coll.find_one({"_id": obj_id})
        return serialize_mongo_doc(doc) if doc else None
    except Exception:
        doc = coll.find_one({"id": product_id})
        return serialize_mongo_doc(doc) if doc else None


def delete_product_from_mongo(product_id: str) -> bool:
    """Delete by MongoDB ObjectId string."""
    coll = get_image_search_collection()
    if coll is None:
        return False

    try:
        obj_id = ObjectId(product_id)
        res = coll.delete_one({"_id": obj_id})
        return res.deleted_count > 0
    except Exception:
        res = coll.delete_one({"id": product_id})
        return res.deleted_count > 0
