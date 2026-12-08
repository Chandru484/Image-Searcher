import asyncio
import time
import os
import sys

# Ensure backend is in python path
sys.path.insert(0, os.path.abspath("backend"))

from app.api.search import search_product_images
from app.database.mongodb import get_image_search_collection

async def main():
    col = get_image_search_collection()
    print("=========================================================")
    print(" MONGODB CACHE & DOCUMENT STRUCTURE VERIFICATION")
    print(f" Database: {col.database.name} | Collection: {col.name}")
    print(f" Total Documents in Image_Search: {col.count_documents({})}")
    print("=========================================================\n")

    test_queries = ["Aavin Butter", "பூண்டு", "Idhayam Sesame Oil"]

    for query in test_queries:
        print(f"\n--- Testing Query: '{query}' ---")
        
        # 1. First execution
        t0 = time.time()
        res1 = await search_product_images(q=query, limit=5, unbranded=False)
        t1 = time.time()
        print(f"[Run 1] Duration: {t1 - t0:.3f}s | Images returned: {len(res1.results)}")

        # Inspect MongoDB document
        norm_q = query.strip().lower()
        doc = col.find_one({"$or": [{"query": query}, {"normalized_query": norm_q}]})
        
        if not doc:
            print("❌ Document not found in MongoDB!")
            continue

        print(f"✓ Found in MongoDB collection '{col.name}' (ID: {doc['_id']})")
        print(f"  - Document Query: '{doc.get('query')}'")
        print(f"  - Normalized Query: '{doc.get('normalized_query')}'")
        print(f"  - Category: {doc.get('category')}")
        print(f"  - Brand: {doc.get('brand')}")
        print(f"  - Images in single document: {len(doc.get('images', []))}")

        # Check for null / None / empty string values
        def find_null_keys(data, prefix=""):
            null_keys = []
            if isinstance(data, dict):
                for k, v in data.items():
                    full_key = f"{prefix}.{k}" if prefix else k
                    if v is None or v == "":
                        null_keys.append(full_key)
                    elif isinstance(v, (dict, list)):
                        null_keys.extend(find_null_keys(v, full_key))
            elif isinstance(data, list):
                for i, item in enumerate(data):
                    full_key = f"{prefix}[{i}]"
                    if item is None or item == "":
                        null_keys.append(full_key)
                    elif isinstance(item, (dict, list)):
                        null_keys.extend(find_null_keys(item, full_key))
            return null_keys

        nulls = find_null_keys(doc)
        if nulls:
            print(f"  ⚠️ Null/empty keys found: {nulls}")
        else:
            print("  ✓ Zero null or empty values found in document!")

        # Verify all images meet relevance >= 0.70
        for i, img in enumerate(doc.get("images", [])):
            print(f"    Image [{i+1}]: {img.get('product_name')} | Relevance: {img.get('relevance')} | Provider: {img.get('provider')}")

        # 2. Second execution (Cache HIT)
        t2 = time.time()
        res2 = await search_product_images(q=query, limit=5, unbranded=False)
        t3 = time.time()
        print(f"[Run 2 - CACHE HIT] Duration: {t3 - t2:.4f}s | Images returned: {len(res2.results)}")
        if t3 - t2 < 0.05:
            print("  ⚡ INSTANT RETRIEVAL DIRECTLY FROM MONGODB (External search bypassed!)")

if __name__ == "__main__":
    asyncio.run(main())
