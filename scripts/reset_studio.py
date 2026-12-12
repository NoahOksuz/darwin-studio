#!/usr/bin/env python3
"""Reset Darwin Studio to a clean slate: remove all runs and wipe the TuringDB gene-bank graph.

What it clears (paths follow RUNS_DIR / TURINGDB_DIR like the app does):
  runs/run_*/            every recorded run (events, assets, videos, scripts, voice-overs)
  runs/genebank.json     the gene bank's memory shadow
  runs/research_cache/   cached Firecrawl / web research (so the next run researches fresh)
  runs/voice_cache/      cached ElevenLabs voice-library queries
  .turingdb/             the TuringDB graph (ideas, lessons, twins, ads)
What it keeps: runs/fal_spend.json (the real-money ledger), runs/seed_docs.json, runs/server.log, .env, code.

By default everything is MOVED to ../darwin-archive/reset-<timestamp>/ so it can be restored.
--delete removes it permanently instead.

The server holds the graph open (exclusive lock) and keeps runs in memory, so it must be stopped first:
the script refuses while something listens on :8000 unless you pass --stop-server.

Usage:
  .venv/bin/python scripts/reset_studio.py                 # dry run: shows what would be cleared
  .venv/bin/python scripts/reset_studio.py --yes           # archive (server must be stopped)
  .venv/bin/python scripts/reset_studio.py --yes --stop-server
  .venv/bin/python scripts/reset_studio.py --yes --delete  # permanent
  .venv/bin/python scripts/reset_studio.py --yes --keep run_151910_b1cd   # keep some runs
Then start the server again, e.g.:
  .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _env_path(name: str, default: Path) -> Path:
    v = os.environ.get(name)
    if not v:  # read the name from .env without printing or loading anything else
        env = REPO / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith(f"{name}="):
                    v = line.split("=", 1)[1].split("#", 1)[0].strip().strip('"').strip("'")
    p = Path(v) if v else default
    return p if p.is_absolute() else REPO / p


def server_listening(port: int = 8000) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def stop_server() -> None:
    out = subprocess.run(["pgrep", "-f", "uvicorn backend.app:app"], capture_output=True, text=True).stdout.split()
    pids = [int(p) for p in out if p.isdigit() and int(p) != os.getpid()]
    for pid in pids:  # the embedded TuringDB swallows SIGTERM, so escalate to SIGKILL
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(2)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    time.sleep(1)
    print(f"stopped server pid(s): {pids or 'none found'}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="actually do it (otherwise: dry run)")
    ap.add_argument("--delete", action="store_true", help="delete permanently instead of archiving")
    ap.add_argument("--stop-server", action="store_true", help="stop the uvicorn server on :8000 first")
    ap.add_argument("--keep", nargs="*", default=[], help="run ids to keep")
    ap.add_argument("--archive-dir", default=str(REPO.parent / "darwin-archive"))
    a = ap.parse_args()

    runs = _env_path("RUNS_DIR", REPO / "runs")
    graph = _env_path("TURINGDB_DIR", REPO / ".turingdb")
    targets = [p for p in sorted(runs.glob("run_*")) if p.is_dir() and p.name not in a.keep]
    targets += [p for p in (runs / "genebank.json", runs / "research_cache", runs / "voice_cache", graph) if p.exists()]

    print(f"{'DELETE' if a.delete else 'ARCHIVE'} {len(targets)} item(s):")
    for p in targets:
        print("  -", p.relative_to(REPO) if p.is_relative_to(REPO) else p)
    if a.keep:
        print("  keeping:", ", ".join(a.keep))
    if not targets:
        print("nothing to clear")
        return 0
    if not a.yes:
        print("\ndry run: add --yes to do it")
        return 0

    if server_listening():
        if not a.stop_server:
            print("\nthe server is running on :8000 (it holds the graph open). Stop it first or pass --stop-server.")
            return 2
        stop_server()
        if server_listening():
            print("server still listening on :8000; aborting")
            return 2

    dest = Path(a.archive_dir) / f"reset-{datetime.now():%Y%m%d-%H%M%S}"
    if not a.delete:
        dest.mkdir(parents=True, exist_ok=True)
    for p in targets:
        if a.delete:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        else:
            shutil.move(str(p), str(dest / p.name))
    print(f"\ndone. {'Deleted permanently.' if a.delete else f'Archived to {dest}'}")
    print("start the server again: .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
