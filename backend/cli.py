"""Text-only Darwin Studio run (milestone 1).

    python -m backend.cli run [--generations 3] [--auto] [--pop 10] [--mock] [--pacing 0]

Human gate (without --auto): Enter = approve, `v <ad_id> [reason]` = veto lineage,
`r <ad_id> [reason]` = rescue, `p <0-1>` = selection pressure, `l <gene> <value>` = lock gene, `q` = quit.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

from backend.models import SOURCE_LABELS


def _short(s: str, n: int = 90) -> str:
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _print_top(run: Any, g: int) -> None:
    for island in run.brief.islands:
        ads = [a for a in run.ads.values() if a.generation == g and a.island == island and a.fitness]
        ads.sort(key=lambda a: -a.primary_fitness)
        print(f"  [{island}] top ads:")
        for a in ads[:3]:
            kind = "mirofish" if "mirofish" in a.fitness else "local_crowd"
            print(f"    {a.id}  {a.primary_fitness:.2f}  {a.species_name:<26} \"{_short(a.headline, 60)}\"  ({SOURCE_LABELS[kind]})")


async def _gate(m: Any, run_id: str, g: int) -> bool:
    print(f"\n== HUMAN GATE (generation {g}) ==  Enter=approve | v <id> | r <id> | p <0-1> | l <gene> <value> | q")
    while True:
        try:
            line = (await asyncio.to_thread(input, "breeder> ")).strip()
        except EOFError:
            line = ""
        if not line:
            await m.approve(run_id, "approved from CLI")
            return True
        cmd, *rest = line.split(maxsplit=2)
        try:
            if cmd == "q":
                return False
            if cmd == "v" and rest:
                ids = await m.veto(run_id, rest[0], rest[1] if len(rest) > 1 else "vetoed from CLI")
                print(f"  vetoed lineage: {', '.join(ids)}")
            elif cmd == "r" and rest:
                await m.rescue(run_id, rest[0], rest[1] if len(rest) > 1 else "rescued from CLI")
                print(f"  rescued {rest[0]}")
            elif cmd == "p" and rest:
                st = await m.set_settings(run_id, {"selection_pressure": float(rest[0])}, "set from CLI")
                print(f"  selection pressure = {st.selection_pressure}")
            elif cmd == "l" and len(rest) >= 2:
                await m.lock_gene(run_id, rest[0], rest[1], "locked from CLI")
                print(f"  locked {rest[0]} = {rest[1]}")
            else:
                print("  ?  Enter | v <id> | r <id> | p <0-1> | l <gene> <value> | q")
        except Exception as e:
            print(f"  error: {e}")


async def run_cmd(args: argparse.Namespace) -> int:
    from backend.config import reload_settings

    if args.mock:
        os.environ["LLM_MODE"] = "mock"
    if args.pacing is not None:
        os.environ["DEMO_PACING"] = str(args.pacing)
    reload_settings()
    from backend.models import BreederSettings, Brief
    from backend.runner import RunManager

    m = RunManager()
    h = m.health()
    print(f"Darwin Studio — LLM: {h['llm']}{' (offline mock)' if h['mock_llm'] else ''} | gene bank: "
          f"{getattr(m.genebank, 'name', '?')} | MiroFish: {h['mirofish']} | fal: {h['fal']}")
    brief = Brief(generations=args.generations, population_per_island=args.pop)
    run = await m.create_run(brief, BreederSettings(auto_approve=args.auto))
    print(f"run {run.id}: {brief.product} — {brief.brand}; islands {', '.join(brief.islands)}")
    await m.start(run.id)
    elog = m.eventlog(run.id)
    kills = 0
    async for ev in elog.subscribe(0):
        t, d = ev.type, ev.data
        if t == "generation_started":
            print(f"\n=== Generation {d['generation']} ({d.get('phase')}) ===")
        elif t == "gen_seeded":
            print(f"  {d['count']} ads in the population")
        elif t == "ad_killed":
            kills += 1
            a = run.ads.get(d["ad_id"])
            print(f"  ☠ {d['ad_id']} [{a.island if a else '?'}] {_short(d['cause_of_death'], 110)}")
        elif t == "judging_done":
            fb = " — FALLBACK" if d.get("fallback_used") else ""
            print(f"  judged {d['island']}: {d['judge']} in {d['duration_s']}s{fb} {d.get('note') or ''}")
        elif t == "awaiting_approval":
            _print_top(run, d["generation"])
            if not await _gate(m, run.id, d["generation"]):
                print("quit.")
                return 0
        elif t == "selection_done":
            print(f"  selection {d['island']}: {len(d['elites'])} elites, {len(d['parents'])} parents, "
                  f"{len(d['culled'])} culled (k={d.get('tournament_size')}, cutoff {d.get('cutoff')})")
        elif t == "generation_committed":
            if run.settings.auto_approve:
                _print_top(run, d["generation"])
            stats = "  ".join(f"{i}: best {s['best']:.2f} mean {s['mean']:.2f}" for i, s in d["stats"].items())
            print(f"  committed gen {d['generation']} ({d.get('genebank')}): {stats}")
        elif t == "cost_update":
            print(f"  $ {d['item']}: +${d['delta_usd']:.4f} (total ${d['total_usd']:.4f})")
        elif t == "log":
            print(f"  [{d.get('level')}] {d.get('message')}")
            if d.get("level") == "info" and "complete" in (d.get("message") or "") or d.get("fatal"):
                break
    if run.status == "error":
        return 1
    fin = await m.start_finals(run.id)
    print("\n=== FINALS (blind labels) ===")
    for label, aid in sorted(fin.labels.items()):
        a = run.ads[aid]
        print(f"  {label}: {a.species_name} [{a.island}] fitness {a.primary_fitness:.2f}\n     \"{a.headline}\"\n     {_short(a.script, 300)}")
    winner = await m.finish(run.id)
    st = run_finished = elog.events[-1].data
    w = run.ads.get(winner)
    print(f"\nWinner: {w.species_name if w else winner} — \"{w.headline if w else ''}\" ({run_finished.get('decided_by')})")
    s = st["stats"]
    print(f"{s['ads_bred']} ads bred · {s['opinions']} opinions · {kills} predator kills · {s['generations']} generations · "
          f"${s['cost_usd']:.2f} · log: {elog.path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.cli")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="run a full evolution in the terminal")
    r.add_argument("--generations", type=int, default=3)
    r.add_argument("--pop", type=int, default=10)
    r.add_argument("--auto", action="store_true", help="auto-approve every human gate")
    r.add_argument("--mock", action="store_true", help="force the offline MockLLM even if a key is configured")
    r.add_argument("--pacing", type=float, default=None, help="seconds between visual events (default: DEMO_PACING)")
    args = ap.parse_args(argv)
    if args.cmd != "run":
        ap.print_help()
        return 2
    return asyncio.run(run_cmd(args))


if __name__ == "__main__":
    sys.exit(main())
