"""Seed the gene bank with competitor ads + reviews.

Usage (from repo root):
  .venv/bin/python scripts/seed_genebank.py                 # Firecrawl if FIRECRAWL_API_KEY, else synthetic samples
  .venv/bin/python scripts/seed_genebank.py --offline       # force bundled synthetic samples
  .venv/bin/python scripts/seed_genebank.py --query "tokyo winter latte" --limit 3
Writes runs/seed_docs.json and calls get_genebank().add_seed_docs(docs).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.models import Brief  # noqa: E402
from backend.seed.firecrawl_seed import firecrawl_available, scrape_seed_docs  # noqa: E402


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--query", action="append", dest="queries", help="search query (repeatable; run per island)")
    ap.add_argument("--limit", type=int, default=4, help="pages per query (default 4)")
    ap.add_argument("--offline", action="store_true", help="use bundled synthetic samples only")
    ap.add_argument("--out", default=str(ROOT / "runs" / "seed_docs.json"))
    ap.add_argument("--no-genebank", action="store_true", help="only write the JSON file")
    args = ap.parse_args(argv)

    if args.offline:
        os.environ["DARWIN_OFFLINE"] = "1"
    brief = Brief()
    mode = "firecrawl" if firecrawl_available() else "offline synthetic samples"
    print(f"[seed] source: {mode}")
    docs = await scrape_seed_docs(brief, args.queries, args.limit)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(docs, indent=1, ensure_ascii=False), encoding="utf-8")
    counts = Counter((d.get("island"), d.get("kind"), d.get("source")) for d in docs)
    print(f"[seed] {len(docs)} docs -> {out}")
    for (isl, kind, src), n in sorted(counts.items(), key=lambda kv: str(kv[0])):
        print(f"        {isl or '-':6} {kind:14} {n:3}  ({src})")

    if args.no_genebank:
        return 0
    try:
        from backend.genebank import get_genebank  # lazy: may be written concurrently
    except Exception as e:
        print(f"[seed] gene bank not available yet ({type(e).__name__}: {e}); docs saved to {out} only.")
        return 0
    try:
        gb = get_genebank()
        if asyncio.iscoroutine(gb):
            gb = await gb
        n = await gb.add_seed_docs(docs)
        print(f"[seed] added {n} seed docs to gene bank '{getattr(gb, 'name', '?')}'")
    except Exception as e:
        print(f"[seed] gene bank seeding failed ({type(e).__name__}: {e}); docs saved to {out} only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
