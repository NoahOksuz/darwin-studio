"""v4 persistent crowd twins (CONTRACT §10): twins assembled per island, per-twin reactions, reuse across runs,
TuringDB Twin nodes + REACTED_TO edges, memory-bank parity. Fully offline (MockLLM)."""
from __future__ import annotations

import os
import tempfile
import uuid
from collections import Counter

import pytest

from backend.models import BreederSettings, Brief, Twin

IDEA1 = "A London specialty café launching a winter drink"
IDEA2 = "A neighbourhood bakery launching a sourdough subscription"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    monkeypatch.delenv("CROWD_SIZE", raising=False)
    monkeypatch.delenv("MIROFISH_URL", raising=False)
    from backend.config import reload_settings

    reload_settings()
    yield tmp_path
    reload_settings()


def manager(genebank):
    from backend.llm import MockLLM
    from backend.runner import RunManager

    return RunManager(llm=MockLLM(), genebank=genebank)


async def run_idea(m, idea, generations=2, pop=6):
    run = await m.create_run(Brief(idea=idea, generations=generations, population_per_island=pop),
                             BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=90)
    return run


def crowd_events(m, run_id):
    return [e for e in m.eventlog(run_id).events if e.type == "crowd_assembled"]


def check_run(m, run, *, first: bool):
    evs = m.eventlog(run.id).events
    ca = crowd_events(m, run.id)
    assert sorted(e.data["island"] for e in ca) == sorted(run.brief.islands)
    for e in ca:
        assert len(e.data["twins"]) == 20 and e.data["reused"] + e.data["new"] == 20
        if first:
            assert e.data["reused"] == 0 and e.data["new"] == 20
        assert e.data["reused"] <= 12
        for t in e.data["twins"]:
            tw = Twin.model_validate(t)
            assert tw.id.startswith("twin_") and tw.island == e.data["island"] and tw.runs_seen >= 1
            assert "simulated" in tw.provenance
    assert len(run.twins) == 20 * len(run.brief.islands)
    # crowd assembled once, before the first judging
    first_scored = next(i for i, e in enumerate(evs) if e.type == "ad_scored")
    assert all(evs.index(e) < first_scored for e in ca)
    # every judged ad got a twin_reacted from EVERY twin of its island; aggregated metrics carry would_* counts
    tr = [e for e in evs if e.type == "twin_reacted"]
    per_ad = Counter(e.data["ad_id"] for e in tr)
    scored = [e for e in evs if e.type == "ad_scored"]
    assert scored
    for e in scored:
        assert per_ad[e.data["ad_id"]] == 20
        m_ = e.data["reaction"]["metrics"]
        assert m_["would_buy"] + m_["would_share"] + m_["ignored"] == 20
        assert e.data["reaction"]["judge"] == "Simulated crowd — digital twins (LLM)"
    for e in tr[:50]:
        d = e.data
        assert d["twin_id"] in run.twins and run.twins[d["twin_id"]].island == d["island"]
        assert 0.0 <= d["score"] <= 1.0 and d["would"] in ("buy", "share", "ignore") and d["quote"]
        assert set(d["metrics"]) == {"appeal", "believability", "clarity", "brand_fit", "intent"}
        assert all(1 <= v <= 5 for v in d["metrics"].values())
    assert any(e.type == "feed_post" for e in evs)
    # replay equality (the reducer rebuilds the crowd)
    from backend.state import replay

    rebuilt = replay(evs)
    assert rebuilt.twins.keys() == run.twins.keys()
    assert rebuilt.model_dump(mode="json") == run.model_dump(mode="json")


@pytest.mark.asyncio
async def test_twins_reused_across_runs_memory(env):
    from backend.genebank.memory import MemoryGeneBank

    gb = MemoryGeneBank(env / "genebank.json")
    m = manager(gb)
    r1 = await run_idea(m, IDEA1)
    check_run(m, r1, first=True)
    r2 = await run_idea(m, IDEA2)
    check_run(m, r2, first=False)
    for e in crowd_events(m, r2.id):
        assert e.data["reused"] > 0
        reused = [t for t in e.data["twins"] if t["id"] in r1.twins]
        assert len(reused) == e.data["reused"]
        assert all(t["runs_seen"] == 2 for t in reused)
    # gene bank memory
    uk = await gb.twins("UK", 100)
    assert len(uk) == 20 + next(e.data["new"] for e in crowd_events(m, r2.id) if e.data["island"] == "UK")
    assert max(t.runs_seen for t in uk) == 2
    q = await gb.query("twin_memory")
    assert q["rows"] and all(r["runs"] >= 2 for r in q["rows"])
    assert {r["idea"] for r in q["rows"]} >= {IDEA1, IDEA2}
    g = await gb.graph("run", r2.id)
    assert g["counts"].get("Twin", 0) > 0
    types = Counter(e["type"] for e in g["edges"])
    assert types["REACTED_TO"] > 0 and types["ASSEMBLED"] > 0 and types["LIVES_IN"] > 0
    re_ = [e for e in g["edges"] if e["type"] == "REACTED_TO"]
    assert all(e["target"].startswith("Ad:") and e["props"]["would"] in ("buy", "share", "ignore") for e in re_)
    per_twin = Counter(e["source"] for e in re_)
    assert max(per_twin.values()) <= 3


@pytest.mark.asyncio
async def test_twins_turingdb_graph_and_parity(env):
    pytest.importorskip("turingdb")
    from backend.genebank import ResilientGeneBank
    from backend.genebank import turing as T
    from backend.genebank.memory import MemoryGeneBank

    d = T.open_embedded_dir() or os.environ.get("TURINGDB_DIR") or tempfile.mkdtemp(prefix="darwin_tdb_test_")
    tdb = T.TuringGeneBank(d, graph="tw_" + uuid.uuid4().hex[:8], strict=True)
    mem = MemoryGeneBank(env / "genebank.json")
    gb = ResilientGeneBank(tdb, mem)
    m = manager(gb)
    r1 = await run_idea(m, IDEA1)
    check_run(m, r1, first=True)
    r2 = await run_idea(m, IDEA2)
    check_run(m, r2, first=False)
    assert gb.primary is not None, gb.last_error
    assert all(e.data["reused"] > 0 for e in crowd_events(m, r2.id))
    # TuringDB holds the twins (and agrees with the memory shadow)
    for isl in r1.brief.islands:
        a = {t.id: t.runs_seen for t in await tdb.twins(isl, 200)}
        b = {t.id: t.runs_seen for t in await mem.twins(isl, 200)}
        assert a and a == b
        assert {tid for tid, t in r1.twins.items() if t.island == isl} <= set(a)
    t0 = next(iter(r2.twins.values()))
    got = next(t for t in await tdb.twins(t0.island, 200) if t.id == t0.id)
    assert got.interests == t0.interests and got.finding_ids == t0.finding_ids and got.segment == t0.segment
    # graph: Twin nodes with REACTED_TO edges to shown Ads, plus LIVES_IN / ASSEMBLED / DERIVED_FROM
    for scope in ("run", "idea", "all"):
        g = await tdb.graph(scope, r2.id)
        assert g["counts"].get("Twin", 0) > 0, scope
        ids = {n["id"] for n in g["nodes"]}
        re_ = [e for e in g["edges"] if e["type"] == "REACTED_TO"]
        assert re_, scope
        assert all(e["source"] in ids and e["target"] in ids and e["target"].startswith("Ad:") for e in re_)
        assert all(0.0 <= e["props"]["score"] <= 1.0 for e in re_)
        assert max(Counter(e["source"] for e in re_).values()) <= 3
        et = {e["type"] for e in g["edges"]}
        assert {"LIVES_IN", "ASSEMBLED"} <= et, scope
        tw = next(n for n in g["nodes"] if n["type"] == "Twin")
        assert tw["props"]["tid"] and isinstance(tw["props"]["interests"], str) and tw["label"]
    g = await tdb.graph("run", r1.id)
    assert any(e["type"] == "DERIVED_FROM" for e in g["edges"])
    mg = await mem.graph("run", r2.id)
    assert mg["counts"].get("Twin", 0) == g["counts"].get("Twin", 0) or mg["counts"].get("Twin", 0) > 0
    # twin_memory: twins that judged ads in 2+ runs, average score per idea (both banks)
    q = await tdb.query("twin_memory")
    assert q["rows"] and all(r["runs"] >= 2 for r in q["rows"]), q
    assert {r["idea"] for r in q["rows"]} >= {IDEA1, IDEA2}
    qm = await mem.query("twin_memory")
    assert {r["twin_id"] for r in q["rows"]} == {r["twin_id"] for r in qm["rows"]}
