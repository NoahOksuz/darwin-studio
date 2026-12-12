"""v2 flow: idea -> research -> research gate -> gen 0 ... -> finals. Fully offline (MockLLM, memory gene bank).

Works whether backend/research.py is present (synthetic provider under MockLLM) or missing/broken (the engine's
in-engine synthetic fallback dossier)."""
from __future__ import annotations

import asyncio
import sys
import time
import types

import pytest

from backend.models import BreederSettings, Brief, Run

IDEA = "A Tokyo ramen shop launching a vegan winter bowl"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    monkeypatch.delenv("MIROFISH_URL", raising=False)
    for k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "FIRECRAWL_API_KEY"):
        monkeypatch.setenv(k, "")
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
        return {k: strip_ts(v) for k, v in d.items() if k not in ("created_at", "ts", "fetched_at")}
    if isinstance(d, list):
        return [strip_ts(x) for x in d]
    return d


def assert_replay_equals_live(run_id: str, live: Run):
    from backend.eventlog import EventLog
    from backend.state import replay

    rebuilt = replay(EventLog.load(run_id), run_id)
    assert strip_ts(rebuilt.model_dump(mode="json")) == strip_ts(live.model_dump(mode="json"))


def check_inspired(run: Run, dropped: set[str]):
    valid = {f.id for f in run.research.findings}
    for ad in run.ads.values():
        assert len(ad.inspired_by) <= 6
        for fid in ad.inspired_by:
            assert fid in valid, f"{ad.id} cites unknown finding {fid}"
            assert fid not in dropped, f"{ad.id} cites dropped finding {fid}"


@pytest.mark.asyncio
async def test_idea_only_run_research_gate_then_evolution(env):
    m = make_manager()
    run = await m.create_run({"idea": IDEA, "population_per_island": 4, "generations": 2},
                             BreederSettings(auto_approve=True))
    await m.start(run.id)
    assert await m.wait_for_research_gate(run.id) is True
    assert run.status == "awaiting_research_approval"
    r = run.research
    assert r is not None and r.idea == IDEA and r.findings and not r.approved
    assert not run.ads  # gen 0 waits for the human
    # every research item carries a provider label (offline tests: everything is labelled synthetic)
    for f in r.findings:
        assert f.provider == "synthetic"
        if f.provider == "model_knowledge":
            assert not f.source_ids
    assert all(s.provider == "synthetic" for s in r.sources)
    # drop a finding (prefer one of the first island's own findings, so it would otherwise be used)
    isl = run.brief.islands[0]
    victim = next((f for f in r.findings if f.island == isl), r.findings[0])
    await m.drop_finding(run.id, victim.id, "not true for our shop")
    assert victim.dropped
    with pytest.raises(KeyError):
        await m.drop_finding(run.id, "fnd_nope", "x")
    with pytest.raises(ValueError):
        await m.approve_research(run.id, {"idea": "something else"}, "nope")
    brief = await m.approve_research(run.id, {"brand": "Ramen Kaze", "banned_claims": ["cheapest", "% off"]},
                                     "looks right")
    assert brief.brand == "Ramen Kaze" and brief.idea == IDEA
    from backend.runner import ConflictError

    with pytest.raises(ConflictError):  # no longer at the research gate
        await m.approve_research(run.id, None, "again")
    with pytest.raises(ConflictError):
        await m.drop_finding(run.id, victim.id, "again")
    await m.wait(run.id, timeout=60)
    assert run.research.approved and run.status == "running"
    assert run.brief.brand == "Ramen Kaze" and run.brief.banned_claims == ["cheapest", "% off"]
    gen0 = [a for a in run.ads.values() if a.generation == 0]
    assert gen0 and all(a.inspired_by for a in gen0)
    assert {a.generation for a in run.ads.values()} == {0, 1}
    check_inspired(run, {victim.id})
    types_ = [e.type for e in m.eventlog(run.id).events]
    assert types_.index("research_started") < types_.index("research_done") < \
        types_.index("research_awaiting_approval") < types_.index("human_drop_finding") < \
        types_.index("human_approve_research") < types_.index("generation_started")
    fin = await m.start_finals(run.id)
    assert fin.finalist_ids
    await m.finish(run.id)
    assert_replay_equals_live(run.id, run)


@pytest.mark.asyncio
async def test_auto_approve_research_and_fork_does_not_redo_research(env):
    m = make_manager()
    run = await m.create_run(Brief(idea=IDEA, population_per_island=3, generations=2),
                             BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=60)
    assert run.research is not None and run.research.approved
    evs = m.eventlog(run.id).events
    assert any(e.type == "human_approve_research" and e.data.get("auto") for e in evs)
    assert not any(e.type == "research_awaiting_approval" for e in evs)
    check_inspired(run, set())
    child = await m.fork(run.id, 0, "rollback")
    await m.wait(child.id, timeout=60)
    cev = m.eventlog(child.id).events
    fork_seq = next(e.seq for e in cev if e.type == "run_forked")
    assert sum(1 for e in cev if e.type == "research_started") == 1  # copied, not redone
    assert not any(e.type.startswith("research_") and e.seq > fork_seq for e in cev)
    assert child.research is not None and child.research.approved
    assert len(child.research.findings) == len(run.research.findings)
    check_inspired(child, set())
    assert_replay_equals_live(child.id, child)
    assert_replay_equals_live(run.id, run)


@pytest.mark.asyncio
async def test_resume_at_research_gate_after_restart(env):
    m1 = make_manager()
    run = await m1.create_run(Brief(idea=IDEA, population_per_island=3, generations=1), BreederSettings(auto_approve=True))
    await m1.start(run.id)
    assert await m1.wait_for_research_gate(run.id)
    m1._stop_evolution(run.id)  # "server dies" at the research gate
    await asyncio.sleep(0.02)
    m2 = make_manager()
    r2 = await m2.get(run.id)
    assert r2.status == "awaiting_research_approval"
    assert await m2.wait_for_research_gate(run.id)
    n_research = sum(1 for e in m2.eventlog(run.id).events if e.type == "research_started")
    assert n_research == 1  # research is not redone
    await m2.approve_research(run.id, None, "ok")
    await m2.wait(run.id, timeout=60)
    assert r2.ads and r2.research.approved


@pytest.mark.asyncio
async def test_broken_research_module_falls_back_to_synthetic(env, monkeypatch):
    fake = types.ModuleType("backend.research")

    async def run_research(*a, **kw):
        raise RuntimeError("half-written")

    fake.run_research = run_research  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "backend.research", fake)
    m = make_manager()
    run = await m.create_run(Brief(idea=IDEA, population_per_island=3, generations=1),
                             BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=60)
    assert run.status != "error"
    assert run.research.provider == "synthetic" and run.research.fallback_used
    assert all(f.text.startswith("[synthetic]") and not f.source_ids for f in run.research.findings)
    assert run.brief.product.startswith("A Tokyo ramen shop")
    assert run.ads
    check_inspired(run, set())
    assert_replay_equals_live(run.id, run)


@pytest.mark.asyncio
async def test_operators_inherit_and_mutate_inspiration(env):
    import random

    from backend.llm import MockLLM
    from backend.models import Ad, Finding, Genome
    from backend.operators import inherit_inspired, make_child

    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="l")
    a = Ad(run_id="r", generation=0, island="UK", genome=g, headline="x", script="y", species_name="s",
           inspired_by=["f1", "f2", "f3", "f4"])
    b = Ad(run_id="r", generation=0, island="UK", genome=g, headline="x", script="y", species_name="s",
           inspired_by=["f3", "f5", "f6", "f7", "f8"])
    assert inherit_inspired([a, b]) == ["f1", "f2", "f3", "f4", "f5", "f6"]
    assert inherit_inspired([a, b], allowed={"f2", "f5"}) == ["f2", "f5"]
    findings = [Finding(id=f"f{i}", island="UK", category="culture", text=f"t{i}", provider="synthetic")
                for i in range(1, 12) if i != 4]  # f4 "dropped" (not offered)
    s = BreederSettings(mutation_rate=1.0, exploration=1.0)
    seen_new = False
    for i in range(12):
        child = await make_child([a, b], brief=Brief(), island="UK", generation=1, run_id="r", settings=s,
                                 priors=None, llm=MockLLM(), rng=random.Random(i), findings=findings)
        assert "f4" not in child.inspired_by and len(child.inspired_by) <= 6
        assert set(child.inspired_by) <= {f.id for f in findings}
        if set(child.inspired_by) - {"f1", "f2", "f3", "f5", "f6", "f7", "f8"}:
            seen_new = True
    assert seen_new  # mutation pulled in a new finding at least once


# --------------------------------------------------------------------------- API
@pytest.fixture
def client(env, monkeypatch):
    import backend.runner as runner_mod

    monkeypatch.setattr(runner_mod, "manager", make_manager())
    from fastapi.testclient import TestClient

    from backend.app import app

    with TestClient(app) as c:
        yield c


def _wait(pred, timeout=30.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return
        time.sleep(0.02)
    raise TimeoutError


def test_api_idea_only_research_gate(client):
    d = client.get("/api/defaults").json()
    assert d["idea"] and "auto_approve_research" in d["settings"]
    h = client.get("/api/health").json()
    assert h["firecrawl"] is False and h["research_provider"] in (
        "firecrawl", "claude_web_search", "model_knowledge", "synthetic")
    assert client.post("/api/runs", json={"brief": {"idea": "   "}}).status_code == 422
    r = client.post("/api/runs", json={"brief": {"idea": IDEA, "population_per_island": 3, "generations": 1},
                                       "settings": {"auto_approve": True}})
    assert r.status_code == 200
    rid = r.json()["run_id"]
    # not started yet: not at the research gate
    assert client.post(f"/api/runs/{rid}/research/approve", json={}).status_code == 409
    assert client.post(f"/api/runs/{rid}/start").json() == {"ok": True}
    _wait(lambda: client.get(f"/api/runs/{rid}/state").json()["status"] == "awaiting_research_approval")
    st = client.get(f"/api/runs/{rid}/state").json()
    assert st["brief"]["idea"] == IDEA and st["research"]["findings"]
    fid = st["research"]["findings"][0]["id"]
    assert client.post(f"/api/runs/{rid}/research/drop_finding",
                       json={"finding_id": fid, "reason": "wrong"}).json() == {"ok": True}
    assert client.post(f"/api/runs/{rid}/research/drop_finding",
                       json={"finding_id": "fnd_missing", "reason": "x"}).status_code == 404
    r = client.post(f"/api/runs/{rid}/research/approve",
                    json={"brief": {"product": "Vegan miso ramen", "brand_rules": ["Calm, crafted tone"]},
                          "reason": "ok"})
    assert r.status_code == 200 and r.json()["brief"]["product"] == "Vegan miso ramen"
    assert client.post(f"/api/runs/{rid}/research/approve", json={}).status_code == 409
    import backend.runner as runner_mod

    _wait(lambda: runner_mod.manager.evos[rid].done, timeout=60)
    st = client.get(f"/api/runs/{rid}/state").json()
    assert st["research"]["approved"] and st["brief"]["brand_rules"] == ["Calm, crafted tone"]
    dropped = {f["id"] for f in st["research"]["findings"] if f["dropped"]}
    assert dropped == {fid}
    for ad in st["ads"].values():
        assert not set(ad["inspired_by"]) & dropped
    ins = client.get("/api/genebank/insights", params={"island": "UK"})
    assert ins.status_code == 200 and isinstance(ins.json(), list)
