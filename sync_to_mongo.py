#!/usr/bin/env python3
"""
MongoDB Utility & Sync Tool for StoreImage Finder
Connection: mongodb://localhost:27017/
Collection: Image_Search
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "backend"))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.database.mongodb import (
    is_mongo_connected,
    get_image_search_collection,
    init_mongo_indexes,
    bulk_save_products_to_mongo,
    MONGODB_URI,
    MONGODB_DB_NAME,
    MONGODB_COLLECTION_NAME,
)
from app.database.connection import SessionLocal
from app.models.product import SavedProduct

def main():
    print("=" * 75)
    print(" MongoDB Status & Sync - StoreImage Finder")
    print(f" Target URI        : {MONGODB_URI}")
    print(f" Target Database   : {MONGODB_DB_NAME}")
    print(f" Target Collection : {MONGODB_COLLECTION_NAME}")
    print("=" * 75)

    if not is_mongo_connected():
        print("\n[ERROR] Unable to connect to MongoDB at", MONGODB_URI)
        print("Please ensure your MongoDB service or mongod process is running.")
        sys.exit(1)

    print("\n[OK] Successfully connected to MongoDB!")
    init_mongo_indexes()

    coll = get_image_search_collection()
    initial_count = coll.count_documents({})
    print(f"Current documents in '{MONGODB_COLLECTION_NAME}': {initial_count}")

    # Check for any SQLite catalogue items to migrate
    db = SessionLocal()
    sqlite_products = db.query(SavedProduct).all()
    db.close()

    if sqlite_products:
        print(f"\nFound {len(sqlite_products)} items in local SQLite catalogue.")
        items_to_sync = [
            {
                "product_name": p.product_name,
                "brand": p.brand,
                "category": p.category,
                "image_url": p.image_url,
                "thumbnail_url": p.thumbnail_url,
                "source": p.source,
                "source_url": p.source_url,
                "license": p.license,
                "creator": p.creator,
                "match_type": p.match_type,
                "relevance": p.relevance,
                "is_unbranded": p.is_unbranded,
            }
            for p in sqlite_products
        ]
        synced = bulk_save_products_to_mongo(items_to_sync)
        print(f"Synced {synced} products to MongoDB collection '{MONGODB_COLLECTION_NAME}'")

    final_count = coll.count_documents({})
    print(f"\nTotal documents in MongoDB collection '{MONGODB_COLLECTION_NAME}': {final_count}")

    # Display sample documents
    if final_count > 0:
        print("\n--- Latest 3 Documents in 'Image_Search' Collection ---")
        for idx, doc in enumerate(coll.find().sort("created_at", -1).limit(3), start=1):
            name = doc.get("product_name", "Unknown")
            brand = doc.get("brand") or "Generic"
            cat = doc.get("category", "Other")
            src = doc.get("source", "Unknown")
            url = doc.get("image_url", "")[:70]
            print(f" {idx}. [{cat}] {name} ({brand}) | Source: {src}")
            print(f"    URL: {url}...")
    print("=" * 75)

if __name__ == "__main__":
    main()
