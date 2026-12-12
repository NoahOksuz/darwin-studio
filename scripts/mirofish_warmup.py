"""Warm the MiroFish cache before a demo: runs the one-time per-island setup (ontology, Zep graph,
agent prepare — several minutes per island) so live generations only pay for the simulation.

    MIROFISH_URL=http://localhost:5001 MIROFISH_DATA_DIR=... \
        .venv/bin/python scripts/mirofish_warmup.py [UK Japan US]

Uses the default Brief (product/brand/audience) unless you pass --brief brief.json; the cache key is
(MIROFISH_URL, island, product|brand|audience_notes), so warm with the brief you will demo.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.judges.mirofish import MiroFishJudge  # noqa: E402
from backend.models import Brief  # noqa: E402


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("islands", nargs="*")
    ap.add_argument("--brief", help="JSON file with a Brief")
    a = ap.parse_args()
    brief = Brief.model_validate(json.loads(Path(a.brief).read_text())) if a.brief else Brief()
    islands = a.islands or brief.islands
    mf = MiroFishJudge()
    if not await mf.available():
        print(f"MiroFish not reachable at {mf.base_url or '(MIROFISH_URL unset)'}")
        return 2
    rc = 0
    for isl in islands:
        if mf.is_warm(isl, brief):
            print(f"{isl}: already warm")
            continue
        t0 = time.time()
        print(f"{isl}: setting up (this can take 5-10 min)...", flush=True)
        try:
            entry = await mf.warm(isl, brief)
            print(f"{isl}: ready, simulation {entry.get('simulation_id')} in {time.time() - t0:.0f}s")
        except Exception as e:
            rc = 1
            print(f"{isl}: FAILED {type(e).__name__}: {str(e)[:300]}")
    return rc


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
