"""v5 Jev, the independent judge agent (CONTRACT §11): feasibility verdict at the research gate, batched ad scoring
every generation, ensemble fitness for selection, crowd-only fallback, replay equality, gene bank Verdict nodes and the
crowd_vs_jev query (memory + TuringDB). Fully offline (MockLLM)."""
from __future__ import annotations

import asyncio
import os
import tempfile
import uuid

import pytest

from backend.models import Ad, BreederSettings, Brief, ensemble_fitness

IDEA = "A London specialty café launching a winter drink"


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


def manager(genebank, llm=None):
    from backend.llm import MockLLM
    from backend.runner import RunManager

    return RunManager(llm=llm or MockLLM(), genebank=genebank)


async def run_idea(m, settings=None, generations=2, pop=6):
    run = await m.create_run(Brief(idea=IDEA, generations=generations, population_per_island=pop),
                             settings or BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=90)
    return run


class JevDownLLM:
    """MockLLM whose Jev tasks fail (as a dead Opus endpoint would) — everything else works."""

    def __new__(cls):
        from backend.llm import MockLLM

        class _L(MockLLM):
            async def complete_json(self, task, system, user, schema, **kw):
                if task.startswith("jev_"):
                    raise RuntimeError("judge model unavailable")
                return await super().complete_json(task, system, user, schema, **kw)

        return _L()


def test_judge_tier_and_mock_tasks(env):
    from backend.llm import PRICING, MockLLM
    from backend.models import SOURCE_LABELS

    llm = MockLLM()
    assert llm.model_for("judge") == "claude-opus-5-5"
    assert llm.model_for("judge") not in (llm.model_for("fast"), llm.model_for("smart"))
    assert PRICING["claude-opus-5-5"] == (4.00, 20.00)
    assert SOURCE_LABELS["jev"].startswith("Jev")
    ctx = {"brief": {"idea": IDEA, "product": "Winter latte", "brand_rules": ["a", "b"], "islands": ["UK"]}}
    a = asyncio.run(llm.complete_json("jev_feasibility", "", "", {}, tier="judge", context=ctx))
    b = asyncio.run(llm.complete_json("jev_feasibility", "", "", {}, tier="judge", context=ctx))
    assert a == b and 0 <= a["score"] <= 10 and a["verdict"] in ("pass", "concerns", "rethink")
    assert 2 <= len(a["reasons"]) <= 3 and 1 <= len(a["risks"]) <= 3 and a["quote"]


def test_jev_never_sees_breeding_context(env):
    """The ad view Jev gets has no parents/origin/inspired_by/lessons/fitness."""
    from backend.judges.jev import ad_view, brief_view

    ad = Ad(run_id="r", generation=1, island="UK", parents=["ad_x"], origin="crossover", inspired_by=["fnd_1"],
            lessons_used=["lsn_1"], fitness={"local_crowd": 0.9},
            genome={k: "v" for k in ("hook", "angle", "emotion", "format", "visual_motif", "claim", "cta",
                                     "audience_lens")},
            headline="H", script="S", species_name="X")
    v = ad_view(ad)
    assert set(v) == {"ad_id", "headline", "script", "hook", "visual", "format", "claim", "cta"}
    bv = brief_view(Brief(), "UK")
    assert "locked_genes" not in bv and bv["market"] == "UK"


@pytest.mark.asyncio
async def test_jev_full_run_memory(env):
    from backend.genebank.memory import MemoryGeneBank
    from backend.state import replay

    gb = MemoryGeneBank(env / "genebank.json")
    m = manager(gb)
    run = await run_idea(m, pop=10)
    evs = m.eventlog(run.id).events
    types = [e.type for e in evs]
    # 1. feasibility right after research_done, before the research gate (auto-approved here)
    i_done, i_feas = types.index("research_done"), types.index("jev_feasibility")
    i_gate = types.index("human_approve_research")
    assert i_done < i_feas < i_gate
    f = evs[i_feas].data
    assert 0 <= f["score"] <= 10 and f["verdict"] in ("pass", "concerns", "rethink") and f["quote"]
    assert f["model"] and "cost_usd" in f
    assert run.jev_feasibility is not None and run.jev_feasibility.score == f["score"]
    # 2. every crowd-judged ad got a jev_scored with jev + ensemble fitness
    scored = {e.data["ad_id"] for e in evs if e.type == "ad_scored"}
    jev = {e.data["ad_id"]: e.data for e in evs if e.type == "jev_scored"}
    assert scored and scored == set(jev)
    w = run.settings.jev_weight
    assert w == 0.5
    for aid, d in jev.items():
        ad = run.ads[aid]
        assert 0 <= d["score"] <= 10
        assert set(d["metrics"]) == {"strategy_fit", "originality", "believability", "claim_risk"}
        assert d["reaction"]["judge_kind"] == "jev" and d["reaction"]["simulated"] is True
        assert ad.fitness["jev"] == pytest.approx(d["score"] / 10, abs=1e-4)
        assert ad.fitness["ensemble"] == pytest.approx(ensemble_fitness(ad.fitness["local_crowd"], ad.fitness["jev"], w))
        assert ad.primary_fitness == ad.fitness["ensemble"]
    # one Jev call per island per generation (batch), scored after that island's crowd
    for e in evs:
        if e.type == "jev_scored":
            prior = [x for x in evs[: evs.index(e)] if x.type == "ad_scored" and x.data["ad_id"] == e.data["ad_id"]]
            assert prior
    # 3. selection uses the ensemble: cutoffs and cause-of-death text mention both judges
    for sd in (e.data for e in evs if e.type == "selection_done"):
        kept = [run.ads[i] for i in sd["elites"] + sd["parents"]]
        if kept:
            assert sd["cutoff"] == pytest.approx(min(a.fitness["ensemble"] for a in kept), abs=1e-4)
    culled = [a for a in run.ads.values() if a.killed_by == "selection"]
    assert culled and all("Jev" in a.cause_of_death and "crowd" in a.cause_of_death for a in culled)
    # 4. replay equality
    assert replay(evs).model_dump(mode="json") == run.model_dump(mode="json")
    # 5. gene bank: Verdict nodes + crowd_vs_jev
    q = await gb.query("crowd_vs_jev")
    assert q["rows"] and "Verdict" in q["cypher"]
    gaps = [r["gap"] for r in q["rows"]]
    assert gaps == sorted(gaps, reverse=True)
    r0 = q["rows"][0]
    assert r0["gap"] == pytest.approx(abs(r0["crowd"] - r0["jev"] / 10), abs=1e-3) and r0["headline"]
    g = await gb.graph("run", run.id)
    assert g["counts"].get("Verdict", 0) > 0
    judges = [e for e in g["edges"] if e["type"] == "JUDGES"]
    assert any(e["target"].startswith("Idea:") for e in judges)
    assert any(e["target"].startswith("Ad:") for e in judges)


@pytest.mark.asyncio
async def test_jev_failure_falls_back_to_crowd(env):
    from backend.genebank.memory import MemoryGeneBank
    from backend.state import replay

    m = manager(MemoryGeneBank(env / "genebank.json"), llm=JevDownLLM())
    run = await run_idea(m)
    evs = m.eventlog(run.id).events
    assert not any(e.type in ("jev_feasibility", "jev_scored") for e in evs)
    warns = [e for e in evs if e.type == "log" and e.data.get("jev_fallback")]
    assert len(warns) >= 1 + len(run.brief.islands)  # feasibility + every island/generation
    assert run.status != "error" and any(e.type == "run_finished" or e.type == "generation_committed" for e in evs)
    judged = [a for a in run.ads.values() if a.fitness]
    assert judged and all("ensemble" not in a.fitness and "jev" not in a.fitness for a in judged)
    assert all(a.primary_fitness == a.fitness["local_crowd"] for a in judged)
    assert replay(evs).model_dump(mode="json") == run.model_dump(mode="json")


@pytest.mark.asyncio
async def test_jev_weight_setting_reweighs_at_gate(env):
    from backend.genebank.memory import MemoryGeneBank
    from backend.state import replay

    m = manager(MemoryGeneBank(env / "genebank.json"))
    run = await m.create_run(Brief(idea=IDEA, generations=1, population_per_island=5),
                             BreederSettings(auto_approve=False, auto_approve_research=True))
    await m.start(run.id)
    for _ in range(400):
        if run.status == "awaiting_approval":
            break
        await asyncio.sleep(0.02)
    assert run.status == "awaiting_approval"
    st = await m.set_settings(run.id, {"jev_weight": 7}, "trust Jev fully")
    assert st.jev_weight == 1.0
    for a in run.ads.values():
        if "jev" in a.fitness:
            assert a.fitness["ensemble"] == pytest.approx(a.fitness["jev"])
    await m.approve(run.id, "go")
    await m.wait(run.id, timeout=60)
    assert replay(m.eventlog(run.id).events).model_dump(mode="json") == run.model_dump(mode="json")


@pytest.mark.asyncio
async def test_jev_turingdb_verdicts(env):
    pytest.importorskip("turingdb")
    from backend.genebank import ResilientGeneBank
    from backend.genebank import turing as T
    from backend.genebank.memory import MemoryGeneBank

    d = T.open_embedded_dir() or os.environ.get("TURINGDB_DIR") or tempfile.mkdtemp(prefix="darwin_tdb_test_")
    tdb = T.TuringGeneBank(d, graph="jev_" + uuid.uuid4().hex[:8], strict=True)
    mem = MemoryGeneBank(env / "genebank.json")
    gb = ResilientGeneBank(tdb, mem)
    m = manager(gb)
    run = await run_idea(m)
    assert gb.primary is not None, gb.last_error
    rows, _ = tdb._read("MATCH (v:Verdict) WHERE v.run_id = $r RETURN v.kind AS kind, v.score AS score", {"r": run.id})
    kinds = [r["kind"] for r in rows]
    assert kinds.count("feasibility") == 1
    n_scored = len({e.data["ad_id"] for e in m.eventlog(run.id).events if e.type == "jev_scored"})
    assert kinds.count("ad") == n_scored
    rows, _ = tdb._read("MATCH (v:Verdict)-[:JUDGES]->(i:Idea) WHERE v.run_id = $r RETURN i.text AS t", {"r": run.id})
    assert rows and rows[0]["t"] == IDEA
    q = await tdb.query("crowd_vs_jev")
    assert q["rows"] and not q.get("error"), q
    mine = [r for r in q["rows"] if r["run_id"] == run.id]
    assert mine and all(r["headline"] for r in mine)
    gaps = [r["gap"] for r in q["rows"]]
    assert gaps == sorted(gaps, reverse=True)
    qm = await mem.query("crowd_vs_jev")
    assert qm["rows"][0]["gap"] == pytest.approx(q["rows"][0]["gap"], abs=1e-3)
    g = await tdb.graph("run", run.id)
    assert g["counts"].get("Verdict", 0) > 0
    ids = {n["id"] for n in g["nodes"]}
    j = [e for e in g["edges"] if e["type"] == "JUDGES"]
    assert j and all(e["source"] in ids and e["target"] in ids for e in j)
    assert any(e["target"].startswith("Idea:") for e in j) and any(e["target"].startswith("Ad:") for e in j)
    # Ad.fitness in the graph is the ensemble
    ad_node = next(n for n in g["nodes"] if n["type"] == "Ad" and n["props"]["id"] in run.ads
                   and "ensemble" in run.ads[n["props"]["id"]].fitness)
    assert ad_node["props"]["fitness"] == pytest.approx(run.ads[ad_node["props"]["id"]].fitness["ensemble"], abs=1e-4)
