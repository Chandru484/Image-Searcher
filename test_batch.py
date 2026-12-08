#!/usr/bin/env python3
"""
StoreImage Finder - Batch Search & Multi-Value Testing Tool
Specifically configured for Tamil Nadu Supermarkets & Departmental Stores.

Usage:
  # 1. Test built-in Tamil Nadu grocery suite (10 items):
  python test_batch.py

  # 2. Test custom list of items from command line:
  python test_batch.py "Aavin Milk" "Aachi Sambar Powder" "Idhayam Sesame Oil" "முருங்கைக்காய்"

  # 3. Test unbranded produce mode:
  python test_batch.py --unbranded "Tomato" "Onion" "Drumstick"

  # 4. Test items from a text file (one item per line):
  python test_batch.py --file items.txt
"""

import sys
import os
import argparse
import asyncio
from typing import List

# Add backend directory to sys.path so it works seamlessly
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "backend"))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from dotenv import load_dotenv
load_dotenv()

# Built-in Tamil Nadu Supermarket Test Suite
DEFAULT_TN_TEST_ITEMS = [
    "Aavin Milk",
    "Aachi Sambar Powder",
    "Idhayam Sesame Oil",
    "Hamam Soap",
    "முருங்கைக்காய்",        # Drumstick in Tamil
    "Ponni Arisi",          # Ponni Boiled Rice in Tanglish
    "chinna vengayam",      # Shallots / Small Onion in Tanglish
    "Britannia Milk Bikis", # Tamil Nadu's favorite biscuit
    "Narasus Coffee",       # Filter coffee
    "Anil Semiya",          # Vermicelli staple
]


async def run_batch_test(queries: List[str], limit: int = 3, unbranded: bool = False, save_mongo: bool = True):
    from app.services.image_search import ImageSearchService
    from app.database.mongodb import is_mongo_connected, bulk_save_products_to_mongo

    service = ImageSearchService()
    mongo_active = save_mongo and is_mongo_connected()

    print("=" * 80)
    print(f" StoreImage Finder - Multi-Value Test for Tamil Nadu")
    print(f" Total Queries: {len(queries)} | Limit per item: {limit} | Unbranded Mode: {unbranded}")
    print(f" MongoDB Storage: {'ACTIVE (mongodb://localhost:27017/ -> collection: Image_Search)' if mongo_active else 'OFF'}")
    print("=" * 80)

    success_count = 0
    total_mongo_saved = 0

    for idx, q in enumerate(queries, start=1):
        clean_q = q.strip()
        if not clean_q:
            continue

        print(f"\n[{idx}/{len(queries)}] Query: '{clean_q}'")
        try:
            res = await service.search(
                query=clean_q,
                limit=limit,
                unbranded_only=unbranded,
            )

            # Metadata output
            lang = res.detected_language or "english"
            cat = res.category
            brand = getattr(res, "brand", None) or "None (Generic / Produce)"

            print(f"  ├─ Detected Language : {lang.upper()}")
            print(f"  ├─ Category          : {cat}")
            print(f"  ├─ Recognized Brand  : {brand}")
            print(f"  ├─ Verified Images   : {len(res.results)} found")

            if res.results:
                success_count += 1
                for img_idx, img in enumerate(res.results, start=1):
                    tag = "[Unbranded]" if img.is_unbranded else "[Branded]"
                    name = getattr(img, "product_name", getattr(img, "title", "Product Image"))
                    print(f"  │  {img_idx}. {tag} {name[:50]}")
                    print(f"  │     Source: {img.source}")
                    print(f"  │     URL   : {img.image_url}")

                if mongo_active:
                    docs = [img.model_dump() for img in res.results]
                    saved = bulk_save_products_to_mongo(docs)
                    total_mongo_saved += saved
                    print(f"  │  └─ [MongoDB] Saved/Updated {saved} docs in 'Image_Search'")
            else:
                print("  │  (No images found in configured sources)")

        except Exception as e:
            print(f"  └─ ERROR: {e}")

    print("\n" + "=" * 80)
    print(f" Completed {len(queries)} searches. Successfully retrieved images for {success_count}/{len(queries)} items.")
    if mongo_active:
        print(f" Total Documents Stored in MongoDB Image_Search Collection: {total_mongo_saved}")
    print("=" * 80)


def main():
    parser = argparse.ArgumentParser(description="Test StoreImage Finder with multiple values")
    parser.add_argument("queries", nargs="*", help="List of product queries to test")
    parser.add_argument("--unbranded", action="store_true", help="Prefer unbranded commodity/produce photographs")
    parser.add_argument("--limit", type=int, default=3, help="Max images per query (default: 3)")
    parser.add_argument("--file", type=str, help="Path to a text file with one product query per line")
    parser.add_argument("--no-mongo", action="store_true", help="Disable saving search results to MongoDB")

    args = parser.parse_args()

    queries = []
    if args.file:
        if not os.path.exists(args.file):
            print(f"Error: File '{args.file}' not found.")
            sys.exit(1)
        with open(args.file, "r", encoding="utf-8") as f:
            queries = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]
    elif args.queries:
        queries = args.queries
    else:
        queries = DEFAULT_TN_TEST_ITEMS

    asyncio.run(
        run_batch_test(
            queries,
            limit=args.limit,
            unbranded=args.unbranded,
            save_mongo=not args.no_mongo,
        )
    )


if __name__ == "__main__":
    main()
