"""Drive one real Darwin Studio run through every gate via the HTTP API, acting as the breeder.

Every human action is sent with a reason, so it shows up in the event log and the replay.

    .venv/bin/python scripts/breed_run.py --idea "..." [--pop 10] [--gens 3] [--render] [--finals] [--finish]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8000"


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": e.read().decode()[:300]}


def say(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def crowd(ad: dict) -> float | None:
    f = ad.get("fitness") or {}
    return f.get("local_crowd", f.get("mirofish"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--idea", required=True)
    ap.add_argument("--pop", type=int, default=10)
    ap.add_argument("--gens", type=int, default=3)
    ap.add_argument("--queries", type=int, default=5)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--finals", action="store_true")
    ap.add_argument("--finish", action="store_true")
    a = ap.parse_args()

    r = call("POST", "/api/runs", {
        "brief": {"idea": a.idea, "islands": ["UK", "Japan", "US"],
                  "population_per_island": a.pop, "generations": a.gens},
        "settings": {"judge": "local_crowd", "research": "auto", "research_queries_per_island": a.queries,
                     "auto_approve": False, "auto_approve_research": False, "render_survivors": a.render},
    })
    rid = r.get("run_id")
    if not rid:
        say(f"create failed: {r}")
        return 1
    say(f"run {rid}: {a.idea}")
    call("POST", f"/api/runs/{rid}/start")
    t0 = time.time()
    handled_gates: set = set()
    while True:
        time.sleep(3)
        st = call("GET", f"/api/runs/{rid}/state")
        status = st.get("status")
        if status == "error":
            say(f"ERROR state: {json.dumps(st)[:400]}")
            return 1
        if status == "awaiting_research_approval" and "research" not in handled_gates:
            handled_gates.add("research")
            res = st.get("research") or {}
            jf = st.get("jev_feasibility") or {}
            say(f"research gate: provider={res.get('provider')} sources={len(res.get('sources', []))} "
                f"findings={len(res.get('findings', []))} competitors={len(res.get('competitors', []))} "
                f"credits={res.get('credits_used')} | Jev {jf.get('score')}/10 {jf.get('verdict')}: {jf.get('quote')}")
            weak = sorted([f for f in res.get("findings", []) if not f.get("source_ids")],
                          key=lambda f: f.get("confidence", 1))[:2]
            for f in weak:
                call("POST", f"/api/runs/{rid}/research/drop_finding",
                     {"finding_id": f["id"], "reason": "Unsourced claim; I only want sourced research driving the ads."})
                say(f"  dropped unsourced finding: {f['text'][:90]}")
            call("POST", f"/api/runs/{rid}/research/approve",
                 {"reason": "Research reads right; breed generation 0 from it."})
            say("  research approved")
        if status == "awaiting_approval":
            g = st.get("current_generation")
            if ("gen", g) in handled_gates:
                continue
            handled_gates.add(("gen", g))
            ads = [ad for ad in st.get("ads", {}).values() if ad.get("generation") == g]
            alive = [ad for ad in ads if ad.get("status") in ("alive", "rescued")]
            dead = [ad for ad in ads if ad.get("status") == "dead"]
            best = sorted(alive, key=lambda ad: -(ad.get("fitness", {}).get("ensemble") or crowd(ad) or 0))[:3]
            say(f"gen {g} gate: {len(alive)} alive, {len(dead)} killed by predators; best: " +
                "; ".join(f"[{b['island']}] {b['headline'][:50]} ({(b.get('fitness', {}).get('ensemble') or 0):.2f})" for b in best))
            if g == 0:
                call("POST", f"/api/runs/{rid}/settings",
                     {"settings": {"selection_pressure": 0.6},
                      "reason": "Lean harder on selection: gen 0 already has clear leaders per market."})
                say("  pressure -> 0.6")
                # Rescue the ad Jev believes in most that the crowd underrates.
                gaps = [(((ad.get("fitness", {}).get("jev") or 0) - (crowd(ad) or 0)), ad) for ad in alive
                        if ad.get("fitness", {}).get("jev") is not None and crowd(ad) is not None]
                if gaps:
                    gap, ad = max(gaps, key=lambda x: x[0])
                    if gap > 0.1:
                        call("POST", f"/api/runs/{rid}/rescue",
                             {"ad_id": ad["id"], "reason": f"Jev rates it {ad['fitness']['jev']*10:.1f}/10 but the crowd "
                                                            f"only {crowd(ad):.2f}; keep that strand alive one more round."})
                        say(f"  rescued {ad['id']} ({ad['headline'][:60]})")
            call("POST", f"/api/runs/{rid}/approve", {"reason": f"Generation {g} reviewed; breed the next one."})
            say(f"  approved gen {g}")
        gens = st.get("generations") or []
        done = (len(gens) >= a.gens and gens[-1].get("status") == "committed" and st.get("lessons"))
        if done and status not in ("awaiting_approval", "awaiting_research_approval"):
            say(f"evolution complete in {time.time()-t0:.0f}s; cost ${st.get('cost_usd_total', 0):.3f}; "
                f"lessons learned: {len(st.get('lessons') or [])}; prior lessons used: {len(st.get('prior_lessons') or [])}")
            for l in (st.get("lessons") or [])[:8]:
                say(f"  lesson [{l.get('island') or 'global'}] {l.get('polarity')}: {l.get('text')} ({l.get('wins')}/{l.get('total')})")
            break
        if time.time() - t0 > 1800:
            say("timeout")
            return 1
    if a.finals:
        # the finals can race the end of evolution (lessons / last commit still settling): retry while 409, up to 60s
        t_f = time.time()
        f = call("POST", f"/api/runs/{rid}/finals")
        while f.get("status") == 409 and time.time() - t_f < 60:
            say(f"  finals not ready yet (409: {str(f.get('error'))[:120]}); retrying")
            time.sleep(3)
            f = call("POST", f"/api/runs/{rid}/finals")
        say(f"finals started: {json.dumps(f)[:300]}")
    if a.finish:
        w = call("POST", f"/api/runs/{rid}/finish", {})
        say(f"finished, winner: {w}")
    st = call("GET", f"/api/runs/{rid}/state")
    say(f"DONE {rid} status={st.get('status')} cost=${st.get('cost_usd_total', 0):.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
