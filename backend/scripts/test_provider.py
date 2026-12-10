#!/usr/bin/env python
"""
Debug script to test individual providers one at a time.
Run: python backend/scripts/test_provider.py "Coca-Cola" --provider "Open Food Facts"
"""

import asyncio
import argparse
import sys
import os

try:
    import pytest as _pytest
    if getattr(_pytest, "__version__", ""):
        _pytest.skip("Legacy debug script, not a pytest test", allow_module_level=True)
except Exception:
    pass

from dotenv import load_dotenv

# Load the project .env file (two levels above this script)
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
load_dotenv(os.path.join(PROJECT_ROOT, '.env'))

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from app.services.image_search_manager import ImageSearchManager
from app.services.query_processor import process_query
import httpx


async def test_single_provider(query: str, provider_name: str, limit: int = 5):
    """Test a single provider by name."""
    manager = ImageSearchManager()
    query_info = process_query(query)
    
    # Find the provider
    target_config = None
    for config in manager.providers:
        if config.name.lower() == provider_name.lower():
            target_config = config
            break
    
    if not target_config:
        print(f"Provider '{provider_name}' not found. Available:")
        for c in manager.providers:
            print(f"  - {c.name}")
        return
    
    print(f"\n=== Testing: {target_config.name} ===")
    print(f"Query: {query}")
    print(f"Category: {query_info.category}")
    print(f"Timeout: {target_config.timeout}s")
    print()
    
    limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        start = asyncio.get_event_loop().time()
        result = await manager._search_with_timeout(
            config=target_config,
            client=client,
            query=query,
            query_info=query_info,
            limit=limit,
        )
        elapsed = asyncio.get_event_loop().time() - start
    
    print(f"Time: {elapsed:.2f}s | Success: {result.success} | Images: {len(result.images)}")
    if result.error:
        print(f"Error: {result.error}")
    
    for i, img in enumerate(result.images):
        print(f"\n  [{i+1}] {img.get('product_name', 'N/A')}")
        print(f"      Brand: {img.get('brand', 'N/A')}")
        print(f"      Source: {img.get('source', 'N/A')}")
        print(f"      URL: {img.get('image_url', 'N/A')[:100]}...")
        if img.get('source_url'):
            print(f"      Source URL: {img.get('source_url')[:100]}...")


async def test_all_providers(query: str, limit: int = 3):
    """Test all providers sequentially."""
    manager = ImageSearchManager()
    query_info = process_query(query)
    
    print(f"\n=== Testing ALL providers for: {query} ===")
    print(f"Category: {query_info.category}\n")
    
    limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        for config in manager.providers:
            print(f"--- {config.name} ---")
            result = await manager._search_with_timeout(
                config=config,
                client=client,
                query=query,
                query_info=query_info,
                limit=limit,
            )
            print(f"  Success: {result.success} | Images: {len(result.images)} | Time: {result.latency_ms:.0f}ms")
            if result.error:
                print(f"  Error: {result.error}")
            for i, img in enumerate(result.images[:2]):
                print(f"  [{i+1}] {img.get('product_name', 'N/A')[:60]}")
                print(f"      URL: {img.get('image_url', 'N/A')[:80]}...")
            print()


def main():
    parser = argparse.ArgumentParser(description="Test image providers individually")
    parser.add_argument("query", help="Search query")
    parser.add_argument("--provider", "-p", help="Specific provider to test (default: all)")
    parser.add_argument("--limit", "-l", type=int, default=5, help="Results per provider")
    args = parser.parse_args()
    
    if args.provider:
        asyncio.run(test_single_provider(args.query, args.provider, args.limit))
    else:
        asyncio.run(test_all_providers(args.query, args.limit))


if __name__ == "__main__":
    main()