"""Stage 3.63 — bulk local image-cache warmer CLI.

Usage (from repo root, backend on PYTHONPATH via the app package):

    .venv\\Scripts\\python.exe backend\\scripts\\warm_image_cache.py products.txt \
        [--searxng http://127.0.0.1:8888] [--limit 5] [--min-cached 3] \
        [--max-attempts 2] [--concurrency 1] [--no-verify-images] [--state state.json]

Input: TXT (one query per line, '#' comments) or CSV (first column / 'query'
header). Requires the same .env MongoDB configuration the backend uses.
Free providers only: DDGS + optional local SearXNG. No paid APIs.
"""

import argparse
import asyncio
import json
import logging
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from app.services.cache_warmer import (  # noqa: E402
    read_product_list,
    warm_batch,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Warm the shared image-search MongoDB cache locally.")
    parser.add_argument("input", help="TXT or CSV product list")
    parser.add_argument("--searxng", default=None, help="Local SearXNG base URL (e.g. http://127.0.0.1:8888)")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--min-cached", type=int, default=3,
                        help="Skip products already having this many valid cached images")
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--no-verify-images", action="store_true",
                        help="Skip dead-image URL checks (faster, lower quality)")
    parser.add_argument("--state", default=None, help="Resume state JSON path (default: <input>.state.json)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    queries = read_product_list(args.input)
    if not queries:
        print("No products found in input.", file=sys.stderr)
        return 2

    state_path = args.state or (args.input + ".state.json")
    print(f"Warming {len(queries)} product(s); state file: {state_path}")
    if args.searxng:
        print(f"SearXNG enabled: {args.searxng}")

    outcomes = asyncio.run(warm_batch(
        queries,
        state_path=state_path,
        concurrency=args.concurrency,
        min_cached=args.min_cached,
        max_attempts=args.max_attempts,
        limit=args.limit,
        searxng_url=args.searxng,
        verify_images=not args.no_verify_images,
    ))

    counts = {}
    for o in outcomes:
        counts[o.status] = counts.get(o.status, 0) + 1
        print(json.dumps(o.to_dict(), ensure_ascii=False))

    print("\n=== SUMMARY ===")
    for status, n in sorted(counts.items()):
        print(f"  {status}: {n}")
    print(f"  total processed: {len(outcomes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
