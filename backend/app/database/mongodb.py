import os
import re
import logging
from typing import Optional, List, Dict, Any, Union
from datetime import datetime, timezone
from bson import ObjectId
from pymongo import MongoClient, UpdateOne
from pymongo.collection import Collection
from pymongo.database import Database

from app.thresholds import MIN_RELEVANCE_THRESHOLD

logger = logging.getLogger("store_image_finder.mongodb")

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017/")
MONGODB_DB_NAME = os.getenv("MONGODB_DATABASE", "image_search_db")
MONGODB_COLLECTION_NAME = os.getenv("MONGODB_COLLECTION", "Image_Search")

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


def _current_relevance(entry: dict, query_info):
    """
    Re-score a cached entry with the current ranking logic, so stored
    relevance values from older ranking rules cannot bypass the live
    relevance contract (for example the fresh-produce identity gate).
    Returns (score, match_type), or None when the entry lacks metadata to
    score safely. match_type is returned so cached entries cannot keep a
    stale classification (e.g. exact_product) after rules tighten.
    """
    if query_info is None:
        return None
    if not entry.get("image_url") or not entry.get("product_name"):
        return None
    try:
        from app.services.image_ranker import calculate_relevance

        # Use the live query category. Stored category metadata can be stale.
        rescored_entry = dict(entry)
        live_category = getattr(query_info, "category", "") or ""
        if live_category:
            rescored_entry["category"] = live_category

        score, match_type = calculate_relevance(rescored_entry, query_info)
    except Exception:
        return None
    return float(score), match_type


def filter_cached_images(
    images: List[Any],
    limit: int = 5,
    query_info=None,
) -> List[dict]:
    """
    Apply the relevance contract and the requested limit to cached images.
    Entries with enough metadata are always re-scored with the current
    ranking logic, so stored relevance from older ranking rules cannot
    bypass the live contract. Entries that cannot be re-scored safely fall
    back to their stored relevance value; legacy records without one are
    treated as a cache miss.
    """
    if not images:
        return []
    max_items = max(1, int(limit))
    kept: List[dict] = []
    for img in images:
        if isinstance(img, dict):
            entry = img
        else:
            entry = img.model_dump() if hasattr(img, "model_dump") else dict(img)
        # Re-score with the current ranking logic whenever the entry carries
        # enough metadata. Stored relevance from older ranking rules is only
        # a fallback for entries that cannot be re-scored safely.
        current = _current_relevance(entry, query_info)
        if current is not None:
            current_score, current_match_type = current
            if current_score < MIN_RELEVANCE_THRESHOLD:
                continue
            rescored = dict(entry)
            rescored["relevance"] = round(current_score, 2)
            rescored["match_type"] = current_match_type
            # Brand metadata backfill: provider extraction can fail while
            # identity evidence still proves the brand. Cached entries
            # written before this fix keep is_unbranded=true/brand=null;
            # correct them on read without touching stored documents.
            try:
                from app.services.image_ranker import brand_evidence_brand
                brand_hit = brand_evidence_brand(entry, query_info)
                if brand_hit and rescored.get("is_unbranded"):
                    rescored["is_unbranded"] = False
                    if not rescored.get("brand"):
                        rescored["brand"] = brand_hit
            except Exception:
                pass
            # Stage 3.62B/C: backfill the independent quality dimensions on
            # read so cache entries written before they existed still carry
            # current provenance/presentation/rights metadata. Cached values
            # are never overwritten - only missing fields are filled.
            try:
                from app.services.image_assessment import assess_result
                assessment = assess_result(entry)
                for key, value in assessment.items():
                    if rescored.get(key) is None:
                        rescored[key] = value
            except Exception:
                pass
            kept.append(rescored)
        elif "relevance" in entry:
            try:
                if float(entry.get("relevance")) < MIN_RELEVANCE_THRESHOLD:
                    continue
            except (TypeError, ValueError):
                continue
            kept.append(entry)
        else:
            continue

    # Quality-first policy: when accepted DDGS images are present, results
    # from other providers are not kept just to fill empty slots. Documents
    # cached before this policy may mix providers; the DDGS entries are the
    # ones the current search behavior would have returned.
    if any((i.get("source") or "") == "DDGS Images" for i in kept):
        kept = [i for i in kept if (i.get("source") or "") == "DDGS Images"]

    return kept[:max_items]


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


class MongoDocument(dict):
    """Dict subclass that allows attribute access to keys."""
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"'MongoDocument' object has no attribute '{name}'")


def serialize_mongo_doc(doc: dict) -> MongoDocument:
    """Format MongoDB document so _id is exposed as string 'id' for API responses."""
    if not doc:
        return MongoDocument()
    res = MongoDocument(doc)
    if "_id" in res:
        res["id"] = str(res["_id"])
        del res["_id"]
    return res


def find_cached_search(
    query: str,
    normalized_query: str,
    unbranded_only: bool = False,
    category: Optional[str] = None,
) -> Optional[dict]:
    """
    Retrieve previously stored search results for a product directly from MongoDB.
    Checks normalized query, original query, and translated query.

    When category is given, only a record with exactly that canonical category
    is returned, so a cache hit cannot cross category boundaries.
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

    if category and category.strip().lower() not in ("", "all", "any"):
        filter_query["$and"].append({"category": category.strip()})

    try:
        doc = coll.find_one(filter_query)
        if doc and doc.get("images"):
            logger.info(
                "[MongoDB Cache HIT] Retrieved %d image(s) directly from MongoDB",
                len(doc["images"]),
            )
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
            # Stage 3.62B quality-contract dimensions (optional, backward compatible)
            "provenance": img_dict.get("provenance"),
            "provenance_domain": img_dict.get("provenance_domain"),
            "provenance_evidence": img_dict.get("provenance_evidence"),
            "presentation_score": img_dict.get("presentation_score"),
            "presentation_flags": img_dict.get("presentation_flags"),
            "white_background": img_dict.get("white_background"),
            "usage_rights": img_dict.get("usage_rights"),
            "usage_rights_evidence": img_dict.get("usage_rights_evidence"),
            "attribution_required": img_dict.get("attribution_required"),
            # Stage 3.70 AI vision verification metadata (optional).
            "ai_verified": img_dict.get("ai_verified"),
            "ai_confidence": img_dict.get("ai_confidence"),
            "ai_product_match": img_dict.get("ai_product_match"),
            "ai_brand_match": img_dict.get("ai_brand_match"),
            "ai_category_match": img_dict.get("ai_category_match"),
            "ai_reasoning": img_dict.get("ai_reasoning"),
            "ai_detected_variant": img_dict.get("ai_detected_variant"),
            "ai_detected_size": img_dict.get("ai_detected_size"),
            "ai_packaging_visible": img_dict.get("ai_packaging_visible"),
            "ai_catalogue_quality": img_dict.get("ai_catalogue_quality"),
            "ai_rejection_reason": img_dict.get("ai_rejection_reason"),
            "ai_verification_key": img_dict.get("ai_verification_key"),
            "ai_verified_at": img_dict.get("ai_verified_at"),
            # Stage 3.78 curated store upload flag (highest cache priority).
            "is_curated": bool(img_dict.get("is_curated", False)) or img_dict.get("source") == "Curated Upload" or None,
        }
        clean_img = clean_mongo_doc(raw_img_doc)
        if not clean_img.get("image_url"):
            continue
        # Only cache images that meet the relevance contract.
        if "relevance" in clean_img:
            try:
                if float(clean_img["relevance"]) < MIN_RELEVANCE_THRESHOLD:
                    continue
            except (TypeError, ValueError):
                continue
        cleaned_images.append(clean_img)

    if not cleaned_images:
        return False

    # Store up to 5 verified relevant images
    cleaned_images = cleaned_images[:5]

    norm_q = search_data.get("normalized_query", "").strip().lower()
    unbranded = bool(search_data.get("unbranded_only", False))

    # Stage 3.72: never let a provider-inferior live result displace verified
    # DDGS images already cached for this query. Render's DDGS SERP differs
    # by egress IP, so a live search there can legitimately return only
    # fact-provider images; overwriting a DDGS-containing doc would destroy
    # good results for every environment sharing this cache. Merge instead:
    # existing DDGS images first, then new non-DDGS images, dedup by URL.
    try:
        existing = coll.find_one(
            {"normalized_query": norm_q, "unbranded_only": unbranded}
        )
    except Exception:
        existing = None
    if existing and existing.get("images"):
        existing_curated = [
            i for i in existing["images"]
            if isinstance(i, dict)
            and (i.get("is_curated") or i.get("source") == "Curated Upload")
            and i.get("image_url")
        ]
        if existing_curated and not search_data.get("is_curated"):
            # Curated uploads have highest priority and can never be overwritten
            # by automatic search results.
            seen = {i["image_url"] for i in existing_curated}
            merged = list(existing_curated)
            for img in cleaned_images:
                url = img.get("image_url")
                if url and url not in seen and len(merged) < 5:
                    merged.append(img)
                    seen.add(url)
            cleaned_images = merged[:5]
        elif search_data.get("is_curated"):
            seen = {i["image_url"] for i in cleaned_images if i.get("image_url")}
            merged = list(cleaned_images)
            for img in existing["images"]:
                if isinstance(img, dict):
                    url = img.get("image_url")
                    if url and url not in seen and len(merged) < 5:
                        merged.append(img)
                        seen.add(url)
            cleaned_images = merged[:5]
        else:
            existing_ddgs = [
                i for i in existing["images"]
                if isinstance(i, dict)
                and i.get("source") == "DDGS Images"
                and i.get("image_url")
            ]
            new_has_ddgs = any(i.get("source") == "DDGS Images" for i in cleaned_images)
            if existing_ddgs and not new_has_ddgs:
                seen = {i["image_url"] for i in existing_ddgs}
                merged = list(existing_ddgs)
                for img in cleaned_images:
                    url = img.get("image_url")
                    if url and url not in seen and len(merged) < 5:
                        merged.append(img)
                        seen.add(url)
                cleaned_images = merged[:5]
                logger.info(
                    "Preserved %d cached DDGS image(s) over provider-inferior "
                    "live result for %s", len(existing_ddgs), norm_q,
                )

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
        "updated_at": datetime.now(timezone.utc),
        # Stage 3.71: records when the provider mix was last checked live, so
        # cache entries that lack the primary DDGS provider can be refreshed
        # once per TTL instead of serving fact-provider-only results forever.
        "provider_mix_checked_at": datetime.now(timezone.utc),
        "is_curated": True if (search_data.get("is_curated") or any(i.get("is_curated") for i in cleaned_images)) else None,
    }
    doc = clean_mongo_doc(raw_doc)

    try:
        coll.update_one(
            {"normalized_query": norm_q, "unbranded_only": unbranded},
            {"$set": doc, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
        logger.info(
            "Stored %d images in MongoDB Image_Search collection", len(cleaned_images)
        )
        return True
    except Exception as e:
        logger.warning(f"Error saving search response to MongoDB: {e}")
        return False


# Only these fields may be written by cache AI re-verification; image URLs,
# ranking data and all other stored fields are never touched.
CACHED_IMAGE_AI_FIELDS = frozenset({
    "ai_verified", "ai_confidence", "ai_product_match", "ai_brand_match",
    "ai_category_match", "ai_reasoning", "ai_detected_variant",
    "ai_detected_size", "ai_packaging_visible", "ai_catalogue_quality",
    "ai_rejection_reason", "ai_verification_key", "ai_verified_at",
})


def update_cached_image_ai_fields(doc: dict, image_url: str, fields: dict) -> bool:
    """
    Persist AI verification metadata onto one image inside a cached search
    document. Uses a positional update so only the matching image's ai_*
    fields change; URLs, relevance and every other field are preserved.
    Returns True when a document was modified.
    """
    coll = get_image_search_collection()
    if coll is None or not doc or not image_url or not fields:
        return False

    set_fields = {
        f"images.$.{key}": value
        for key, value in fields.items()
        if key in CACHED_IMAGE_AI_FIELDS
    }
    if not set_fields:
        return False

    doc_id = doc.get("_id") or doc.get("id")
    if doc_id is not None:
        try:
            from bson import ObjectId
            if isinstance(doc_id, str):
                doc_id = ObjectId(doc_id)
        except Exception:
            pass
        flt = {"_id": doc_id, "images.image_url": image_url}
    else:
        flt = {
            "normalized_query": (doc.get("normalized_query") or "").strip().lower(),
            "unbranded_only": bool(doc.get("unbranded_only", False)),
            "images.image_url": image_url,
        }

    try:
        res = coll.update_one(flt, {"$set": set_fields})
        return res.modified_count > 0
    except Exception as e:
        logger.warning(f"Error updating cached image AI fields: {e}")
        return False


def save_product_to_mongo(payload: dict, tenant_id: str = None) -> dict:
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
        "updated_at": datetime.now(timezone.utc),
    }
    doc = clean_mongo_doc(raw_doc)
    if tenant_id:
        doc["tenant_id"] = tenant_id
    image_url = doc.get("image_url")
    if not image_url:
        return {}

    filt = {"image_url": image_url}
    if tenant_id:
        filt["tenant_id"] = tenant_id
    res = coll.find_one_and_update(
        filt,
        {"$set": doc, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
        upsert=True,
        return_document=True,
    )
    return serialize_mongo_doc(res)


def bulk_save_products_to_mongo(products: List[dict]) -> int:
    """Save multiple products to MongoDB. Returns count of saved/updated documents."""
    coll = get_image_search_collection()
    if coll is None:
        return 0

    saved_count = 0
    for payload in products:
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
            "updated_at": datetime.now(timezone.utc),
        }
        doc = clean_mongo_doc(raw_doc)
        image_url = doc.get("image_url")
        if not image_url:
            continue

        try:
            coll.find_one_and_update(
                {"image_url": image_url},
                {"$set": doc, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
                upsert=True,
                return_document=True,
            )
            saved_count += 1
        except Exception as e:
            logger.warning(f"Error saving product to MongoDB: {e}")

    return saved_count


def get_saved_products_from_mongo(
    skip: int = 0,
    limit: int = 100,
    category: Optional[str] = None,
    tenant_id: str = None,
) -> List[dict]:
    """Retrieve saved products or queries from MongoDB."""
    coll = get_image_search_collection()
    if coll is None:
        return []

    filter_query = {"product_name": {"$exists": True}}
    if tenant_id:
        filter_query["tenant_id"] = tenant_id
    if category and category.lower() != "all":
        filter_query["category"] = category

    cursor = coll.find(filter_query).sort("created_at", -1).skip(skip).limit(limit)
    out = []
    for doc in cursor:
        d = serialize_mongo_doc(doc)
        # If it's a response document with an 'images' list, flatten primary image or return doc
        out.append(d)
    return out


def get_product_by_id_from_mongo(product_id: str, tenant_id: str = None) -> Optional[dict]:
    """Retrieve by MongoDB ObjectId string."""
    coll = get_image_search_collection()
    if coll is None:
        return None

    try:
        filt = {"_id": ObjectId(product_id)}
        if tenant_id:
            filt["tenant_id"] = tenant_id
        doc = coll.find_one(filt)
        if not doc and not tenant_id:
            # fallback for legacy unscoped lookup only if no tenant specified
            pass
        return serialize_mongo_doc(doc) if doc else None
    except Exception:
        filt = {"id": product_id}
        if tenant_id:
            filt["tenant_id"] = tenant_id
        doc = coll.find_one(filt)
        return serialize_mongo_doc(doc) if doc else None


def get_tenant_collection():
    client = get_mongo_client()
    if client is None:
        return None
    try:
        db = client[MONGODB_DB_NAME]
        return db["tenants"]
    except Exception:
        return None


def get_api_key_collection():
    client = get_mongo_client()
    if client is None:
        return None
    try:
        db = client[MONGODB_DB_NAME]
        return db["api_keys"]
    except Exception:
        return None


def get_tenant_by_id_mongo(tenant_id: str) -> Optional[dict]:
    coll = get_tenant_collection()
    if coll is None:
        return None
    try:
        from bson import ObjectId
        try:
            doc = coll.find_one({"_id": ObjectId(tenant_id)})
        except Exception:
            doc = coll.find_one({"id": tenant_id}) or coll.find_one({"tenant_id": tenant_id})
        return serialize_mongo_doc(doc) if doc else None
    except Exception:
        return None


def get_api_key_by_hash_mongo(key_hash: str) -> Optional[dict]:
    coll = get_api_key_collection()
    if coll is None:
        return None
    try:
        doc = coll.find_one({"key_hash": key_hash})
        return serialize_mongo_doc(doc) if doc else None
    except Exception:
        return None


def create_tenant_mongo(name: str) -> dict:
    coll = get_tenant_collection()
    if coll is None:
        return {}
    import uuid
    from datetime import datetime, timezone
    tid = str(uuid.uuid4())
    doc = {"_id": None}
    # store id as string field for cross-db consistency
    raw = {
        "id": tid,
        "name": name,
        "status": "active",
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    try:
        res = coll.insert_one(raw)
        raw["_id"] = res.inserted_id
        return serialize_mongo_doc(raw)
    except Exception:
        return {}


def create_api_key_mongo(tenant_id: str, key_hash: str, key_prefix: str, name: str = None, permissions: list = None, expires_at=None, key_hash_version: int = 1) -> dict:
    coll = get_api_key_collection()
    if coll is None:
        return {}
    import uuid, json
    from datetime import datetime, timezone
    kid = str(uuid.uuid4())
    raw = {
        "id": kid,
        "tenant_id": tenant_id,
        "key_hash": key_hash,
        "key_hash_version": key_hash_version,
        "key_prefix": key_prefix,
        "name": name,
        "permissions": json.dumps(permissions or []),
        "status": "active",
        "created_at": datetime.now(timezone.utc),
        "expires_at": expires_at,
        "revoked_at": None,
        "last_used_at": None,
        "is_active": True,
    }
    try:
        res = coll.insert_one(raw)
        raw["_id"] = res.inserted_id
        return serialize_mongo_doc(raw)
    except Exception:
        return {}


def revoke_api_key_mongo(key_id: str, tenant_id: str) -> bool:
    coll = get_api_key_collection()
    if coll is None:
        return False
    from datetime import datetime, timezone
    try:
        res = coll.update_one(
            {"id": key_id, "tenant_id": tenant_id},
            {"$set": {"status": "revoked", "is_active": False, "revoked_at": datetime.now(timezone.utc)}},
        )
        return res.modified_count > 0
    except Exception:
        return False


def update_api_key_hash_mongo(key_id: str, new_hash: str, new_version: int, old_hash: str = None, old_version=None):
    coll = get_api_key_collection()
    if coll is None:
        return
    try:
        filt = {"id": key_id}
        if old_hash is not None:
            filt["key_hash"] = old_hash
        if old_version is None:
            filt["key_hash_version"] = None
        else:
            filt["key_hash_version"] = old_version
        coll.update_one(filt, {"$set": {"key_hash": new_hash, "key_hash_version": new_version}})
    except Exception:
        pass


def update_api_key_last_used_mongo(key_id: str):
    coll = get_api_key_collection()
    if coll is None:
        return
    from datetime import datetime, timezone
    try:
        coll.update_one({"id": key_id}, {"$set": {"last_used_at": datetime.now(timezone.utc)}})
    except Exception:
        pass


def migrate_saved_products_to_legacy_mongo(legacy_tenant_id: str) -> int:
    """Assign tenant_id to saved-product docs lacking it. Skip cache docs (those with 'images')."""
    coll = get_image_search_collection()
    if coll is None:
        return 0
    count = 0
    try:
        cursor = coll.find({"product_name": {"$exists": True}, "$or": [{"tenant_id": {"$exists": False}}, {"tenant_id": None}]})
        for doc in cursor:
            # skip cache docs just in case
            if "images" in doc and isinstance(doc.get("images"), list):
                continue
            try:
                res = coll.update_one(
                    {"_id": doc["_id"], "$or": [{"tenant_id": {"$exists": False}}, {"tenant_id": None}]},
                    {"$set": {"tenant_id": legacy_tenant_id}},
                )
                if res.modified_count > 0:
                    count += 1
            except Exception:
                pass
    except Exception:
        pass
    return count


def delete_product_from_mongo(product_id: str, tenant_id: str = None) -> bool:
    """Delete by MongoDB ObjectId string."""
    coll = get_image_search_collection()
    if coll is None:
        return False

    try:
        obj_id = ObjectId(product_id)
        filt = {"_id": obj_id}
        if tenant_id:
            filt["tenant_id"] = tenant_id
        res = coll.delete_one(filt)
        return res.deleted_count > 0
    except Exception:
        filt = {"id": product_id}
        if tenant_id:
            filt["tenant_id"] = tenant_id
        res = coll.delete_one(filt)
        return res.deleted_count > 0
