"""State reducer tests: replaying events.jsonl through apply_event must equal the live in-memory Run."""
from __future__ import annotations

from typing import get_args

import pytest

from backend.models import AdStatus, BreederSettings, Brief, Event, EventType, Finals, Run


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    monkeypatch.delenv("MIROFISH_URL", raising=False)
    from backend.config import reload_settings

    reload_settings()
    yield tmp_path
    reload_settings()


def make_manager():
    from backend.genebank.memory import MemoryGeneBank
    from backend.llm import MockLLM
    from backend.runner import RunManager

    return RunManager(llm=MockLLM(), genebank=MemoryGeneBank())


def strip_ts(d):
    if isinstance(d, dict):
        return {k: strip_ts(v) for k, v in d.items() if k not in ("created_at", "ts")}
    if isinstance(d, list):
        return [strip_ts(x) for x in d]
    return d


def assert_replay_equals_live(run_id: str, live: Run):
    from backend.eventlog import EventLog
    from backend.state import replay

    events = EventLog.load(run_id)  # from disk, not memory
    assert events
    rebuilt = replay(events, run_id)
    assert strip_ts(rebuilt.model_dump(mode="json")) == strip_ts(live.model_dump(mode="json"))


@pytest.mark.asyncio
async def test_replay_equals_live_auto_run(env):
    m = make_manager()
    run = await m.create_run(Brief(), BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=60)
    await m.start_finals(run.id)
    await m.vote("A", "v1")
    await m.vote("B", "v2")
    await m.export_finals(run.id)
    await m.finish(run.id)
    assert_replay_equals_live(run.id, run)


@pytest.mark.asyncio
async def test_replay_equals_live_with_human_actions_and_fork(env):
    m = make_manager()
    run = await m.create_run(Brief(generations=2), BreederSettings(auto_approve=False, auto_approve_research=True))
    await m.start(run.id)
    await m.wait_for_gate(run.id)
    gen0 = [a for a in run.ads.values() if a.generation == 0]
    alive = [a for a in gen0 if a.status == AdStatus.alive]
    dead = [a for a in gen0 if a.status == AdStatus.dead]
    await m.veto(run.id, alive[0].id, "nope")
    if dead:
        await m.rescue(run.id, dead[0].id, "second chance")
    await m.lock_gene(run.id, "cta", "Pop in on your way home.", "keep it local")
    await m.set_settings(run.id, {"selection_pressure": 0.8, "elite_count": 1}, "tighter")
    await m.approve(run.id, "go")
    await m.wait_for_gate(run.id)
    # replay mid-run (paused at gate 1) matches too
    assert_replay_equals_live(run.id, run)
    await m.approve(run.id, "go again")
    await m.wait(run.id, timeout=60)
    assert_replay_equals_live(run.id, run)
    # get() of an unknown-to-memory run rebuilds from disk
    m2 = make_manager()
    again = await m2.get(run.id)
    assert again.status == run.status and len(again.ads) == len(run.ads)
    # fork replay
    child = await m.fork(run.id, 0, "rollback")
    await m.wait_for_gate(child.id)
    await m.approve(child.id, "breed")
    await m.wait_for_gate(child.id)
    await m.approve(child.id, "finish")
    await m.wait(child.id, timeout=60)
    assert child.parent_run_id == run.id
    assert_replay_equals_live(child.id, child)
    runs = await m.list_runs()
    assert {r["id"] for r in runs} >= {run.id, child.id}
    assert all(r["recorded"] for r in runs)


def test_reducer_covers_every_event_type():
    from backend import state

    for t in get_args(EventType):
        assert t in (state.__doc__ or ""), f"{t} missing from reducer table"


def test_reducer_semantics_synthetic():
    from backend.models import Ad, Genome
    from backend.state import apply_event

    run = Run(id="r", brief=Brief())
    seq = iter(range(1000))

    def ev(t, d):
        return Event(seq=next(seq), run_id="r", type=t, data=d)

    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="l")
    base = Run(id="r", brief=Brief(product="X"), settings=BreederSettings(elite_count=3))
    apply_event(run, ev("run_started", {"run": base.model_dump(mode="json", exclude={"ads"})}))
    assert run.status == "running" and run.brief.product == "X" and run.settings.elite_count == 3
    apply_event(run, ev("run_forked", {"parent_run_id": "p", "from_generation": 1, "reason": "x"}))
    assert run.parent_run_id == "p" and run.forked_from_generation == 1
    apply_event(run, ev("generation_started", {"generation": 0, "phase": "seed"}))
    a1 = Ad(id="a1", run_id="r", generation=0, island="UK", genome=g, headline="h", script="s", species_name="L x")
    a2 = Ad(id="a2", run_id="r", generation=0, island="UK", genome=g, headline="h", script="s", species_name="L y")
    for a in (a1, a2):
        apply_event(run, ev("ad_born", {"ad": a.model_dump(mode="json")}))
    assert run.generations[0].ad_ids == ["a1", "a2"]
    apply_event(run, ev("gen_seeded", {"generation": 0, "ad_ids": ["a1", "a2"], "count": 2}))
    assert run.generations[0].status == "screening"
    apply_event(run, ev("predator_verdict", {"ad_id": "a1", "predator": "predator_truth", "verdict": "kill", "reason": "x"}))
    apply_event(run, ev("ad_killed", {"ad_id": "a1", "generation": 0, "killed_by": "predator_truth", "cause_of_death": "lie"}))
    assert run.ads["a1"].status == AdStatus.dead and run.ads["a1"].killed_by == "predator_truth"
    apply_event(run, ev("feed_post", {"ad_id": "a2", "island": "UK", "actor": "p", "action": "like", "text": "t"}))
    apply_event(run, ev("ad_scored", {"ad_id": "a2", "reaction": {}, "fitness": {"local_crowd": 0.7}}))
    assert run.ads["a2"].fitness == {"local_crowd": 0.7}
    apply_event(run, ev("judging_done", {"generation": 0, "island": "UK", "judge": "J", "judge_kind": "local_crowd",
                                         "duration_s": 1, "fallback_used": True, "note": ""}))
    assert run.generations[0].judge_used == "J" and run.generations[0].fallback_used
    apply_event(run, ev("awaiting_approval", {"generation": 0, "summary": {}}))
    assert run.status == "awaiting_approval"
    apply_event(run, ev("human_rescue", {"ad_id": "a1", "reason": "r"}))
    assert run.ads["a1"].status == AdStatus.rescued and run.ads["a1"].cause_of_death is None
    apply_event(run, ev("human_veto", {"ad_id": "a2", "lineage_ad_ids": ["a2"], "reason": "ugh"}))
    assert run.ads["a2"].status == AdStatus.vetoed and "ugh" in run.ads["a2"].cause_of_death
    apply_event(run, ev("human_lock_gene", {"gene": "hook", "value": "H", "reason": ""}))
    assert run.brief.locked_genes == {"hook": "H"}
    apply_event(run, ev("human_lock_gene", {"gene": "hook", "value": None, "reason": ""}))
    assert run.brief.locked_genes == {}
    apply_event(run, ev("human_set_pressure", {"settings": BreederSettings(selection_pressure=0.9).model_dump(),
                                               "changed": {}, "reason": ""}))
    assert run.settings.selection_pressure == 0.9
    apply_event(run, ev("human_approve", {"generation": 0, "reason": ""}))
    assert run.status == "running" and run.generations[0].status == "approved"
    apply_event(run, ev("selection_done", {"generation": 0, "island": "UK", "elites": [], "parents": [], "culled": []}))
    apply_event(run, ev("ad_culled", {"ad_id": "a1", "generation": 0, "cause_of_death": "slow"}))
    assert run.ads["a1"].killed_by == "selection"
    apply_event(run, ev("generation_committed", {"generation": 0, "commits": {"UK": "c1"}, "stats": {}, "duration_s": 2.5}))
    assert run.generations[0].status == "committed" and run.generations[0].commits == {"UK": "c1"}
    apply_event(run, ev("asset_rendered", {"ad_id": "a2", "asset": {"url": "/x.png", "cost_usd": 0.04}}))
    assert run.ads["a2"].assets[0].url == "/x.png" and run.ads["a2"].cost_usd == pytest.approx(0.04)
    apply_event(run, ev("cost_update", {"delta_usd": 0.1, "total_usd": 0.5, "item": "x", "category": "llm"}))
    assert run.cost_usd_total == 0.5
    fin = Finals(finalist_ids=["a2"], labels={"A": "a2"}, votes={"A": 0}, voting_open=True)
    apply_event(run, ev("finals_started", {"finals": fin.model_dump()}))
    assert run.status == "finals" and run.finals.voting_open
    apply_event(run, ev("finals_exported", {"text": "t"}))
    apply_event(run, ev("finals_imported", {"source": "manual", "reactions": [
        {"ad_id": "a2", "judge": "brox", "judge_kind": "brox", "score": 0.6, "simulated": False},
        {"ad_id": "a2", "judge": "brox", "judge_kind": "brox", "score": 0.8, "simulated": False}]}))
    assert run.ads["a2"].fitness["brox"] == pytest.approx(0.7) and run.finals.brox_imported
    apply_event(run, ev("vote_cast", {"label": "A", "votes": {"A": 3}}))
    assert run.finals.votes == {"A": 3}
    apply_event(run, ev("genebank_query", {"name": "q", "cypher": "", "rows": [], "ms": 1}))
    apply_event(run, ev("log", {"level": "info", "message": "hi"}))
    apply_event(run, ev("run_finished", {"winner_id": "a2", "stats": {}}))
    assert run.status == "finished" and not run.finals.voting_open
    # garbage never raises
    apply_event(run, ev("ad_killed", {"ad_id": "nope"}))
    apply_event(run, ev("ad_born", {"broken": True}))
