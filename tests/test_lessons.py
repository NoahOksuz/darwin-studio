"""v3 cross-idea memory: run 1 distils lessons, run 2 (a different idea) loads them and seeds from them.
Fully offline (MockLLM, memory gene bank; works whether or not the gene bank has the v3 lesson methods)."""
from __future__ import annotations

import pytest

from backend.models import BreederSettings, Lesson, Run

IDEA_1 = "A London specialty café launching a winter drink"
IDEA_2 = "A Kyoto stationery brand launching a fountain pen"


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


async def full_run(m, idea: str) -> Run:
    run = await m.create_run({"idea": idea, "population_per_island": 4, "generations": 2},
                             BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=120)
    assert run.status != "error"
    return run


def events_of(m, run_id: str, type_: str):
    return [e for e in m.logs[run_id].events if e.type == type_]


@pytest.mark.asyncio
async def test_lessons_carry_across_ideas(env):
    m = make_manager()

    # ---- run 1: no prior lessons yet; distils lessons after the final commit (before finals)
    r1 = await full_run(m, IDEA_1)
    pl1 = events_of(m, r1.id, "prior_lessons_loaded")
    assert len(pl1) == 1 and pl1[0].data["lessons"] == []
    assert set(pl1[0].data["cross_idea_stats"]) == set(r1.brief.islands)
    types = [e.type for e in m.logs[r1.id].events]
    assert types.index("prior_lessons_loaded") < types.index("research_started")
    ll = events_of(m, r1.id, "lessons_learned")
    assert len(ll) == 1
    last_commit = max(i for i, t in enumerate(types) if t == "generation_committed")
    assert types.index("lessons_learned") > last_commit
    assert r1.lessons and len(r1.lessons) >= 1
    for l in r1.lessons:
        assert l.id.startswith("lsn_") and l.run_id == r1.id and l.idea == IDEA_1
        assert l.source == "synthetic"  # MockLLM
        assert len(l.text.split()) <= 30
        assert l.island is None or l.island in r1.brief.islands
        assert 0 <= l.wins <= l.total == len(l.evidence_ad_ids)
        for aid in l.evidence_ad_ids:
            assert aid in r1.ads
            if l.island:
                assert r1.ads[aid].island == l.island
    assert sum(1 for l in r1.lessons if l.island is None) <= 3
    for isl in r1.brief.islands:
        assert sum(1 for l in r1.lessons if l.island == isl) <= 4
    assert_replay_equals_live(r1.id, r1)

    # finals + finish: lessons are not distilled twice
    await m.start_finals(r1.id)
    await m.finish(r1.id)
    assert len(events_of(m, r1.id, "lessons_learned")) == 1

    # ---- run 2: a different idea loads run 1's lessons and cites them in gen 0
    r2 = await full_run(m, IDEA_2)
    pl2 = events_of(m, r2.id, "prior_lessons_loaded")
    assert len(pl2) == 1
    loaded = {x["id"] for x in pl2[0].data["lessons"]}
    r1_ids = {l.id for l in r1.lessons}
    assert loaded and loaded <= r1_ids
    assert {l.id for l in r2.prior_lessons} == loaded
    gen0 = [a for a in r2.ads.values() if a.generation == 0]
    cited = [a for a in gen0 if a.lessons_used]
    assert cited, "no gen-0 ad used a prior lesson"
    for a in r2.ads.values():
        assert len(a.lessons_used) <= 4
        assert set(a.lessons_used) <= loaded
    # children/elites carry their parents' lessons
    gen1 = [a for a in r2.ads.values() if a.generation == 1]
    for a in gen1:
        if a.origin in ("crossover", "mutation", "elite"):
            parents_l = {lid for p in a.parents for lid in r2.ads[p].lessons_used}
            assert set(a.lessons_used) <= parents_l
    # run 2's own lessons never include run 1's ids
    assert r2.lessons and not ({l.id for l in r2.lessons} & r1_ids)
    assert_replay_equals_live(r2.id, r2)


@pytest.mark.asyncio
async def test_finals_before_last_generation_still_learns(env):
    m = make_manager()
    run = await m.create_run({"idea": IDEA_1, "population_per_island": 4, "generations": 3},
                             BreederSettings(auto_approve=False, auto_approve_research=True))
    await m.start(run.id)
    assert await m.wait_for_gate(run.id) == 0
    await m.start_finals(run.id)
    await m.finish(run.id)
    ll = events_of(m, run.id, "lessons_learned")
    assert len(ll) == 1 and run.lessons
    types = [e.type for e in m.logs[run.id].events]
    assert types.index("lessons_learned") < types.index("run_finished")
    assert_replay_equals_live(run.id, run)


@pytest.mark.asyncio
async def test_genebank_routes(env, monkeypatch):
    import httpx

    import backend.runner as runner_mod
    from backend.app import app

    m = make_manager()
    monkeypatch.setattr(runner_mod, "manager", m)
    r1 = await full_run(m, IDEA_1)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        for scope in ("all", "idea", "run"):
            res = await c.get("/api/genebank/graph", params={"scope": scope, "run_id": r1.id, "limit": 50})
            assert res.status_code == 200
            g = res.json()
            for k in ("nodes", "edges", "cypher", "ms", "backend", "counts"):
                assert k in g
        res = await c.get("/api/genebank/lessons")
        assert res.status_code == 200
        rows = res.json()
        # (the gene bank may dedupe near-identical texts across islands)
        assert rows and {x["id"] for x in rows} <= {l.id for l in r1.lessons}
        for x in rows:
            Lesson.model_validate(x)
        res = await c.get("/api/genebank/lessons", params={"island": "Japan"})
        assert res.status_code == 200
        assert all(x["island"] in ("Japan", None) for x in res.json())


def test_mock_seed_honours_lessons():
    import asyncio

    from backend.llm import MockLLM
    from backend.models import Brief
    from backend.seeding import seed_generation

    les = [Lesson(id="lsn_aaaa", run_id="r0", idea="x", island="UK", polarity="works", text="UK: wry humour wins",
                  gene_key="emotion", gene_value="wry humour", wins=3, total=4, evidence_ad_ids=[]),
           Lesson(id="lsn_bbbb", run_id="r0", idea="x", island="Japan", polarity="works", text="Japan only",
                  gene_key="emotion", gene_value="calm", wins=3, total=4)]
    ads = asyncio.run(seed_generation(Brief(), "UK", 6, None, MockLLM(), run_id="rt", lessons=les))
    used = [a for a in ads if a.lessons_used]
    assert used and all(set(a.lessons_used) <= {"lsn_aaaa"} for a in ads)  # Japan lesson never offered to UK
    assert any(a.genome.emotion == "wry humour" for a in used)
