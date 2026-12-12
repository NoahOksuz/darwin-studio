"""Text-only Darwin Studio run (milestone 1).

    python -m backend.cli run [--idea "A London specialty café launching a winter drink"] [--generations 3]
                              [--auto] [--pop 10] [--mock] [--pacing 0] [--research auto|firecrawl|...]

The idea is the only input: the research phase derives the brief. Research gate (without --auto):
Enter = approve the derived brief, `d <finding_id> [reason]` = drop a finding, `q` = quit.
Human gate (without --auto): Enter = approve, `v <ad_id> [reason]` = veto lineage,
`r <ad_id> [reason]` = rescue, `p <0-1>` = selection pressure, `l <gene> <value>` = lock gene, `q` = quit.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

from backend.models import RESEARCH_PROVIDER_LABELS, SOURCE_LABELS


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


def _print_research(run: Any, per_island: int = 3) -> None:
    r = run.research
    if r is None:
        print("  (no research)")
        return
    label = RESEARCH_PROVIDER_LABELS.get(r.provider, r.provider)
    live = [f for f in r.findings if not f.dropped]
    print(f"  provider: {label}{' (cached)' if r.cached else ''}{' — FALLBACK' if r.fallback_used else ''}")
    print(f"  {len(r.sources)} sources · {len(live)} findings · {len(r.competitors)} competitors · "
          f"{r.credits_used} credits · ${r.cost_usd:.4f} · {r.duration_s:.1f}s")
    for island in [*run.brief.islands, None]:
        fs = sorted([f for f in live if f.island == island], key=lambda f: -f.confidence)
        if not fs:
            continue
        print(f"  [{island or 'all markets'}] top findings:")
        for f in fs[:per_island]:
            src = "" if f.source_ids else "  (UNSOURCED)"
            print(f"    {f.id}  {f.category:<12} {_short(f.text, 100)}{src}")
    comps = r.competitors[:5]
    if comps:
        print("  competitors: " + "; ".join(f"{c.name} [{c.island or 'all'}]: {_short(c.angle, 50)}" for c in comps))
    b = run.brief
    print(f"  derived brief: {b.product} — {b.brand}")
    print(f"    audience: {_short(b.audience_notes, 160)}")
    print(f"    brand rules: {'; '.join(b.brand_rules)}")
    print(f"    banned claims: {', '.join(b.banned_claims)}")


async def _research_gate(m: Any, run_id: str) -> bool:
    print("\n== RESEARCH GATE ==  Enter=approve | d <finding_id> [reason] | q")
    while True:
        try:
            line = (await asyncio.to_thread(input, "research> ")).strip()
        except EOFError:
            line = ""
        if not line:
            await m.approve_research(run_id, None, "approved from CLI")
            return True
        cmd, *rest = line.split(maxsplit=2)
        try:
            if cmd == "q":
                return False
            if cmd == "d" and rest:
                await m.drop_finding(run_id, rest[0], rest[1] if len(rest) > 1 else "dropped from CLI")
                print(f"  dropped {rest[0]}")
            else:
                print("  ?  Enter | d <finding_id> [reason] | q")
        except Exception as e:
            print(f"  error: {e}")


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
    print(f"research provider (auto): {h.get('research_provider')} | firecrawl key: {h['firecrawl']}")
    brief = Brief(idea=args.idea or Brief().idea, generations=args.generations, population_per_island=args.pop)
    run = await m.create_run(brief, BreederSettings(auto_approve=args.auto, auto_approve_research=args.auto,
                                                    research=args.research))
    print(f"run {run.id}: idea \"{brief.idea}\"; islands {', '.join(brief.islands)}")
    await m.start(run.id)
    elog = m.eventlog(run.id)
    kills = 0
    async for ev in elog.subscribe(0):
        t, d = ev.type, ev.data
        if t == "research_started":
            print(f"\n=== Research ({RESEARCH_PROVIDER_LABELS.get(d.get('provider'), d.get('provider'))}) ===")
        elif t == "research_query" and d.get("status") in ("done", "failed"):
            print(f"  search [{d.get('island')}] {d.get('category')}: {_short(d.get('query') or '', 70)} "
                  f"-> {d.get('results', 0)} results{' (FAILED)' if d.get('status') == 'failed' else ''}")
        elif t == "research_done":
            print(f"  research done{(': ' + d['note']) if d.get('note') else ''}")
        elif t == "research_awaiting_approval":
            _print_research(run)
            if not await _research_gate(m, run.id):
                print("quit.")
                return 0
        elif t == "human_approve_research" and d.get("auto"):
            _print_research(run)
        elif t == "generation_started":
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
    r.add_argument("--idea", type=str, default=None, help="the product idea (the only input; default: the demo idea)")
    r.add_argument("--research", type=str, default="auto",
                   choices=["auto", "firecrawl", "claude_web_search", "model_knowledge", "synthetic"])
    r.add_argument("--generations", type=int, default=3)
    r.add_argument("--pop", type=int, default=10)
    r.add_argument("--auto", action="store_true", help="auto-approve every human gate (research gate too)")
    r.add_argument("--mock", action="store_true", help="force the offline MockLLM even if a key is configured")
    r.add_argument("--pacing", type=float, default=None, help="seconds between visual events (default: DEMO_PACING)")
    args = ap.parse_args(argv)
    if args.cmd != "run":
        ap.print_help()
        return 2
    return asyncio.run(run_cmd(args))


if __name__ == "__main__":
    sys.exit(main())
