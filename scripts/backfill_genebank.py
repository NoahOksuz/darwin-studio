"""Backfill the TuringDB gene bank from every recorded run (runs/*/events.jsonl).

Gives the "big query" (hooks_japan_not_uk, top_genes_by_island, ...) history across runs.
v2 logs also carry the research phase (research_source/finding/competitor/profile, brief_derived,
human_drop_finding, human_approve_research) and Ad.inspired_by: those become Idea/Source/Finding/Competitor/
IslandProfile nodes and INSPIRED_BY edges in the same per-run change (winning_insights, prior_insights).
v3 logs also carry cross-idea memory: lessons_learned -> Lesson nodes + LEARNED/ABOUT/EVIDENCED_BY/ABOUT_GENE
edges; prior_lessons_loaded -> (Run)-[:RECALLED]->(Lesson) (the recalled lessons are created if missing, never
overwritten); Ad.lessons_used -> (Ad)-[:USED_LESSON]->(Lesson). Runs are ingested oldest first so recalled
lessons usually already exist.
One TuringDB change per run (~150 MB on disk each: TuringDB pre-allocates per-property segment files), idempotent: nodes are MERGEd by ids, and runs
already in the bank are skipped unless --force.

Usage (from repo root, with the backend STOPPED — an embedded TuringDB data dir is exclusively
locked by one process):
  .venv/bin/python scripts/backfill_genebank.py
  .venv/bin/python scripts/backfill_genebank.py --runs-dir runs --data-dir .turingdb --graph darwin
  .venv/bin/python scripts/backfill_genebank.py --dry-run          # only list what would be ingested
  .venv/bin/python scripts/backfill_genebank.py --force            # re-ingest runs already present
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.models import Event  # noqa: E402


def _default_dirs() -> tuple[Path, Path]:
    try:
        from backend.config import get_settings

        s = get_settings()
        return Path(s.runs_dir), Path(s.turing_dir)
    except Exception:  # pragma: no cover
        return ROOT / "runs", ROOT / ".turingdb"


def read_events(path: Path) -> list[Event]:
    out: list[Event] = []
    with path.open(encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(Event.model_validate(json.loads(line)))
            except Exception as e:
                print(f"  ! {path.parent.name}: skipping bad line {i}: {e}")
    return out


def main(argv: list[str] | None = None) -> int:
    runs_default, data_default = _default_dirs()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", default=str(runs_default))
    ap.add_argument("--data-dir", default=str(data_default), help="TuringDB data dir (TURINGDB_DIR)")
    ap.add_argument("--graph", default="darwin")
    ap.add_argument("--force", action="store_true", help="re-ingest runs that already exist in the bank")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    files = sorted(Path(args.runs_dir).glob("*/events.jsonl"), key=lambda f: (f.stat().st_mtime, f.name))
    print(f"[backfill] {len(files)} recorded run(s) in {args.runs_dir}")
    if not files:
        return 0
    if args.dry_run:
        for f in files:
            print(f"  - {f.parent.name}")
        return 0

    from backend.genebank.turing import TuringGeneBank

    try:
        bank = TuringGeneBank(args.data_dir, graph=args.graph)
    except Exception as e:
        print(f"[backfill] cannot open TuringDB at {args.data_dir}: {e}")
        print("           (is the backend or a `turingdb` server using this data dir? stop it first)")
        return 2

    res = bank._read("MATCH (r:Run) RETURN r.id AS id")[0]  # noqa: SLF001 - script is part of the module
    present = {r["id"] for r in res if r.get("id")}
    t0 = time.time()
    done = 0
    for f in files:
        events = read_events(f)
        if not events:
            print(f"  - {f.parent.name}: empty log")
            continue
        run_id = events[0].run_id
        if run_id in present and not args.force:
            print(f"  = {run_id}: already in the bank (use --force to re-ingest)")
            continue
        try:
            commits = bank.ingest_events(events)
        except Exception as e:
            print(f"  ! {run_id}: ingest failed: {e}")
            continue
        n_ads = sum(1 for ev in events if ev.type == "ad_born")
        n_fnd = sum(1 for ev in events if ev.type == "research_finding")
        n_src = sum(1 for ev in events if ev.type == "research_source")
        research = f", research: {n_fnd} findings / {n_src} sources" if n_fnd or n_src else ""
        n_les = sum(len(ev.data.get("lessons") or []) for ev in events if ev.type == "lessons_learned")
        n_rec = sum(len(ev.data.get("lessons") or []) for ev in events if ev.type == "prior_lessons_loaded")
        lessons = f", lessons: {n_les} learned / {n_rec} recalled" if n_les or n_rec else ""
        print(f"  + {run_id}: {len(events)} events, {n_ads} ads{research}{lessons} -> commit "
              f"{', '.join(commits.values())}")
        done += 1
    print(f"[backfill] ingested {done} run(s) in {time.time() - t0:.1f}s; bank now: {bank.stats()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
