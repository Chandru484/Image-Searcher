"""CLI: discover manufacturer-hosted product images.

Usage (from repo root):
    .venv/Scripts/python.exe backend/scripts/discover_manufacturer_images.py \
        [--companies "Aachi,Sakthi"] [--match "chilli,turmeric"] \
        [--out scratch/manufacturer_images.json]

Discovers official manufacturer product images via the registry in
app.services.manufacturer_discovery. Read-only, polite, free.
Output records preserve image_url, source page, company and provenance.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.manufacturer_discovery import (
    MANUFACTURER_SOURCES, discover_source, iter_sources,
)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--companies", default="",
                    help="comma-separated company name filters")
    ap.add_argument("--match", default="",
                    help="comma-separated keywords; keeps products whose "
                         "title/handle/variant sizes match any keyword")
    ap.add_argument("--sources", default="",
                    help="path to JSON file overriding MANUFACTURER_SOURCES")
    ap.add_argument("--out", default="",
                    help="output JSON path (default: stdout summary only)")
    ap.add_argument("--delay", type=float, default=1.0)
    args = ap.parse_args()

    companies = {c.strip().lower() for c in args.companies.split(",") if c.strip()}
    keywords = [k.strip().lower() for k in args.match.split(",") if k.strip()]

    if args.sources:
        sources = json.loads(Path(args.sources).read_text(encoding="utf-8"))
    else:
        sources = list(iter_sources())

    all_results = []
    for src in sources:
        comp = src.get("company", "").lower()
        dom = src.get("domain", "").lower()
        if companies and not any(c in comp or c in dom for c in companies):
            continue
        found = discover_source(src, delay=args.delay)
        print(f"{src.get('company','?')}: {len(found)} image candidates")
        all_results.extend(found)

    if keywords:
        def keep(r):
            hay = " ".join(str(r.get(k, "")) for k in
                           ("title", "handle", "variant_sizes", "alt"))
            hay = hay.lower()
            return any(k in hay for k in keywords)
        all_results = [r for r in all_results if keep(r)]
        print(f"after --match filter: {len(all_results)}")

    # dedupe by image_url
    seen, deduped = set(), []
    for r in all_results:
        if r["image_url"] not in seen:
            seen.add(r["image_url"])
            deduped.append(r)

    out = {"count": len(deduped), "results": deduped}
    text = json.dumps(out, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out} ({len(deduped)} images)")
    else:
        print(text[:4000])


if __name__ == "__main__":
    main()
