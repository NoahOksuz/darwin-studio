"""Core engine tests — fully offline (MockLLM, memory gene bank, no pacing)."""
from __future__ import annotations

import asyncio
import random
import time

import pytest

from backend.models import SOURCE_LABELS, Ad, AdStatus, BreederSettings, Brief, Genome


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


async def full_run(m, generations=3, pop=10, auto=True, **settings):
    run = await m.create_run(Brief(generations=generations, population_per_island=pop),
                             BreederSettings(auto_approve=auto, **{"auto_approve_research": True, **settings}))
    await m.start(run.id)
    if auto:
        await m.wait(run.id, timeout=60)
    return run


def best_by_gen(run):
    out = {}
    for g in sorted({a.generation for a in run.ads.values()}):
        per_island = []
        for isl in run.brief.islands:
            f = [a.primary_fitness for a in run.ads.values() if a.generation == g and a.island == isl and a.fitness]
            per_island.append(max(f) if f else 0.0)
        out[g] = sum(per_island) / len(per_island)
    return out


@pytest.mark.asyncio
async def test_full_offline_run(env):
    m = make_manager()
    t0 = time.time()
    run = await full_run(m)
    elapsed = time.time() - t0
    assert elapsed < 30, elapsed
    assert m.health()["llm"] == "mock"
    assert len(run.ads) == 90
    assert [g.index for g in run.generations] == [0, 1, 2]
    assert all(g.status == "committed" and set(g.commits) == {"UK", "Japan", "US"} for g in run.generations)
    events = m.eventlog(run.id).events
    types = [e.type for e in events]
    assert types[0] == "run_started"
    assert [e.seq for e in events] == list(range(len(events)))
    # predators killed something, every death has a cause
    killed = [a for a in run.ads.values() if a.killed_by in ("predator_brand", "predator_truth")]
    assert len(killed) >= 1
    for a in run.ads.values():
        if a.status in (AdStatus.dead, AdStatus.vetoed):
            assert a.cause_of_death, a.id
    culled = [a for a in run.ads.values() if a.killed_by == "selection"]
    assert culled and all("fitness" in a.cause_of_death for a in culled)
    # fitness climbs on average. The crowd score is now partly RELATIVE (feed-round attention is rank-normalised
    # within the island, CONTRACT §12), so compare the absolute per-ad rating component across generations.
    rating = {e.data["ad_id"]: e.data["reaction"]["metrics"].get("rating", e.data["reaction"]["score"])
              for e in events if e.type == "ad_scored"}
    best = {}
    for g in (0, 2):
        per = [max([rating[a.id] for a in run.ads.values() if a.generation == g and a.island == isl
                    and a.id in rating] or [0.0]) for isl in run.brief.islands]
        best[g] = sum(per) / len(per)
    assert best[2] >= best[0] - 0.02, best
    fr = [e for e in events if e.type == "feed_round"]
    assert len(fr) == 9 and all(e.data["picks"] for e in fr)
    # honesty: every crowd score carries its label, simulated, mock provenance
    scored = [e for e in events if e.type == "ad_scored"]
    assert scored
    for e in scored:
        r = e.data["reaction"]
        assert r["judge"] == SOURCE_LABELS["local_crowd"]
        assert r["simulated"] is True
        assert "mock LLM (offline)" in r["provenance"]
    assert any(e.type == "feed_post" for e in events)
    jd = [e for e in events if e.type == "judging_done"]
    assert len(jd) == 9 and all(e.data["fallback_used"] is False for e in jd)
    # every ad has a Latin-ish species name and a <=60 word script
    for a in run.ads.values():
        assert len(a.species_name.split()) == 2
        assert len(a.script.split()) <= 60
    # personas cached per island
    for isl in run.brief.islands:
        assert (env / "runs" / run.id / f"personas_{isl}.json").exists()


@pytest.mark.asyncio
async def test_islands_diverge_and_genebank(env):
    m = make_manager()
    run = await full_run(m)
    pri = await m.genebank.priors("Japan")
    assert pri.get("hook")
    assert all(0 <= p["win_rate"] <= 1 for p in pri["hook"])
    q = await m.genebank.query("hooks_japan_not_uk")
    assert q["backend"] == "memory" and "MATCH" in q["cypher"] and isinstance(q["rows"], list) and q["ms"] >= 0
    d = await m.genebank.diff_islands(run.id, "UK", "Japan")
    assert set(d["genes"]) == {"hook", "angle", "emotion", "format", "visual_motif", "claim", "cta", "audience_lens"}
    # persisted and reloadable
    from backend.genebank.memory import MemoryGeneBank

    again = MemoryGeneBank()
    assert (await again.priors("Japan")).get("hook")
    # a second run benefits from priors (smoke: it runs)
    run2 = await full_run(m, generations=1)
    assert len(run2.ads) == 30


def _ad(i, f, status=AdStatus.alive, island="UK"):
    g = Genome(hook=f"h{i}", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="l")
    return Ad(id=f"ad_{i:02d}", run_id="r", generation=0, island=island, genome=g, headline="h", script="s",
              species_name="Latte test", status=status, fitness={"local_crowd": f})


def test_selection_rules():
    from backend.operators import parents_kept, select, tournament_size

    assert tournament_size(0) == 2 and tournament_size(1) == 6 and tournament_size(0.5) == 4
    gentle = BreederSettings(selection_pressure=0.0)
    brutal = BreederSettings(selection_pressure=1.0)
    assert parents_kept(gentle) > parents_kept(brutal)
    ads = [_ad(i, i / 10) for i in range(10)]
    ads[0].status = AdStatus.rescued          # worst ad, rescued
    ads[9].status = AdStatus.vetoed           # best ad, vetoed
    ads[5].status = AdStatus.dead
    elites, parents, culled = select(ads, brutal, random.Random(1))
    ids = lambda xs: {a.id for a in xs}  # noqa: E731
    assert ids(elites) == {"ad_08", "ad_07"}
    assert "ad_00" in ids(parents)
    assert "ad_09" not in ids(elites) | ids(parents) | ids(culled)
    assert "ad_05" not in ids(elites) | ids(parents) | ids(culled)
    assert not (ids(elites) & ids(parents)) and not (ids(parents) & ids(culled))
    _, p_gentle, c_gentle = select(ads, gentle, random.Random(1))
    assert len(c_gentle) < len(culled)


@pytest.mark.asyncio
async def test_predators_kill_rule_breakers(env):
    from backend.llm import MockLLM
    from backend.predators import screen

    brief = Brief()
    good = _ad(1, 0.5)
    bad1 = _ad(2, 0.5)
    bad1.genome.claim = "boosts immunity all winter long"
    bad2 = _ad(3, 0.5)
    bad2.genome.cta = "50% off today only"
    verdicts = await screen([good, bad1, bad2], brief, MockLLM())
    kills = {(a, p) for a, p, v, _ in verdicts if v == "kill"}
    assert ("ad_02", "predator_truth") in kills
    assert ("ad_03", "predator_brand") in kills
    assert not any(a == "ad_01" for a, _ in kills)
    assert len(verdicts) == 6


@pytest.mark.asyncio
async def test_human_gate_veto_rescue_lock(env):
    m = make_manager()
    run = await full_run(m, generations=3, auto=False)
    g = await m.wait_for_gate(run.id)
    assert g == 0 and run.status == "awaiting_approval"
    gen0 = [a for a in run.ads.values() if a.generation == 0]
    dead = [a for a in gen0 if a.status == AdStatus.dead]
    alive = sorted([a for a in gen0 if a.status == AdStatus.alive], key=lambda a: -a.primary_fitness)
    assert dead, "predators should have killed someone in gen 0"
    victim = alive[0]
    vetoed = await m.veto(run.id, victim.id, "off-brand vibe")
    assert vetoed == [victim.id] and run.ads[victim.id].status == AdStatus.vetoed
    saved = dead[0]
    await m.rescue(run.id, saved.id, "I like the energy")
    assert run.ads[saved.id].status == AdStatus.rescued
    await m.lock_gene(run.id, "hook", "Rain on the window. Latte in hand.", "keep the rain")
    st = await m.set_settings(run.id, {"selection_pressure": 0.9}, "be brutal")
    assert st.selection_pressure == 0.9
    with pytest.raises(ValueError):
        await m.lock_gene(run.id, "not_a_gene", "x", "")
    assert await m.approve(run.id, "looks good")
    g = await m.wait_for_gate(run.id)
    assert g == 1
    ev = [e for e in m.eventlog(run.id).events if e.type == "selection_done" and e.data["generation"] == 0]
    assert len(ev) == 3
    for e in ev:
        assert victim.id not in e.data["elites"] + e.data["parents"]
    sel_saved = [e for e in ev if e.data["island"] == saved.island][0]
    assert saved.id in sel_saved.data["parents"]
    gen1 = [a for a in run.ads.values() if a.generation == 1]
    assert gen1 and all(a.genome.hook == "Rain on the window. Latte in hand." for a in gen1)
    assert all(victim.id not in a.parents for a in gen1)
    # veto a gen-0 parent at gate 1: its alive gen-1 descendants go too
    parent_id = next(p for a in gen1 if a.status == AdStatus.alive for p in a.parents
                     if run.ads[p].generation == 0 and run.ads[p].status in (AdStatus.alive, AdStatus.rescued))
    kids = [a.id for a in gen1 if parent_id in a.parents and a.status in (AdStatus.alive, AdStatus.rescued)]
    lineage = await m.veto(run.id, parent_id, "kill the line")
    assert parent_id in lineage and kids and set(kids) <= set(lineage)
    assert all(run.ads[i].status == AdStatus.vetoed for i in lineage)
    await m.lock_gene(run.id, "hook", None, "unlock")
    assert "hook" not in run.brief.locked_genes
    await m.set_settings(run.id, {"auto_approve": True}, "finish it")  # releases the gate
    await m.wait(run.id, timeout=60)
    assert len(run.generations) == 3 and run.generations[-1].status == "committed"
    types = [e.type for e in m.eventlog(run.id).events]
    for t in ("awaiting_approval", "human_veto", "human_rescue", "human_lock_gene", "human_set_pressure", "human_approve"):
        assert t in types


@pytest.mark.asyncio
async def test_fork_rollback(env):
    m = make_manager()
    parent = await full_run(m, generations=3)
    child = await m.fork(parent.id, 0, "try brutal pressure from gen 0")
    assert child.id != parent.id and child.parent_run_id == parent.id and child.forked_from_generation == 0
    # parent settings were auto_approve -> fork continues without a gate
    await m.wait(child.id, timeout=60)
    clog = m.eventlog(child.id).events
    assert clog[0].type == "run_started" and all(e.run_id == child.id for e in clog)
    assert [e.seq for e in clog] == list(range(len(clog)))
    assert any(e.type == "run_forked" for e in clog)
    p0 = {a.id for a in parent.ads.values() if a.generation == 0}
    c0 = {a.id for a in child.ads.values() if a.generation == 0}
    assert p0 == c0
    p1 = {a.id for a in parent.ads.values() if a.generation == 1}
    c1 = {a.id for a in child.ads.values() if a.generation == 1}
    assert c1 and not (p1 & c1)
    assert all(a.run_id == child.id for a in child.ads.values())
    assert [g.index for g in child.generations] == [0, 1, 2]
    with pytest.raises(ValueError):
        await m.fork(parent.id, 7, "nope")


@pytest.mark.asyncio
async def test_fork_waits_for_approval(env):
    m = make_manager()
    parent = await full_run(m, generations=2, auto=False)
    await m.wait_for_gate(parent.id)
    await m.approve(parent.id)
    await m.wait_for_gate(parent.id)  # gate of gen 1 (gen 0 committed)
    child = await m.fork(parent.id, 0, "rollback")
    g = await m.wait_for_gate(child.id)
    assert g == 0
    await m.set_settings(child.id, {"selection_pressure": 1.0, "auto_approve": True}, "brutal")
    await m.wait(child.id, timeout=60)
    assert child.settings.selection_pressure == 1.0
    assert any(a.generation == 1 for a in child.ads.values())
    await m.set_settings(parent.id, {"auto_approve": True}, "done")
    await m.wait(parent.id, timeout=60)


@pytest.mark.asyncio
async def test_finals_vote_finish(env):
    m = make_manager()
    run = await full_run(m)
    fin = await m.start_finals(run.id)
    assert sorted(fin.labels) == ["A", "B", "C"] and len(set(fin.labels.values())) == 3
    assert fin.voting_open and run.status == "finals"
    last = max(a.generation for a in run.ads.values())
    assert all(run.ads[i].generation == last for i in fin.finalist_ids)
    assert len({run.ads[i].island for i in fin.finalist_ids}) == 3
    cv = await m.current_vote()
    assert cv["open"] and [f["label"] for f in cv["finalists"]] == ["A", "B", "C"]
    assert "id" not in cv["finalists"][0] and "fitness" not in cv["finalists"][0]
    r1 = await m.vote("b", "phone-1")
    assert r1["ok"] and r1["votes"]["B"] == 1
    r2 = await m.vote("B", "phone-1")
    assert not r2["ok"] and r2["votes"]["B"] == 1
    assert (await m.vote("C", "phone-2"))["ok"]
    assert (await m.vote("B", "phone-3"))["ok"]
    text = await m.export_finals(run.id, "text")
    assert text and any(e.type == "finals_exported" for e in m.eventlog(run.id).events)
    winner = await m.finish(run.id)
    assert winner == fin.labels["B"]
    last_ev = m.eventlog(run.id).events[-1]
    assert last_ev.type == "run_finished"
    st = last_ev.data["stats"]
    assert st["ads_bred"] == 90 and st["generations"] == 3 and st["opinions"] > 90 and "cost_usd" in st
    assert run.status == "finished" and not run.finals.voting_open
    assert not (await m.vote("A", "phone-9"))["ok"]


@pytest.mark.asyncio
async def test_mirofish_unreachable_falls_back(env, monkeypatch):
    monkeypatch.setenv("MIROFISH_URL", "http://127.0.0.1:9")
    from backend.config import reload_settings

    reload_settings()
    m = make_manager()
    run = await full_run(m, generations=1, judge="auto")
    jd = [e for e in m.eventlog(run.id).events if e.type == "judging_done"]
    assert len(jd) == 3
    assert all(e.data["fallback_used"] and e.data["judge_kind"] == "local_crowd" for e in jd)
    assert run.generations[0].fallback_used


@pytest.mark.asyncio
async def test_eventlog_subscribe_and_load(env):
    from backend.eventlog import EventLog

    log = EventLog("run_test_log")
    for i in range(3):
        await log.append("log", {"level": "info", "message": f"m{i}"})
    got = []

    async def reader():
        async for ev in log.subscribe(from_seq=1):
            got.append(ev.seq)
            if ev.seq == 4:
                return

    task = asyncio.create_task(reader())
    await asyncio.sleep(0.01)
    await log.append("log", {"level": "info", "message": "m3"})
    await log.append("log", {"level": "info", "message": "m4"})
    await asyncio.wait_for(task, 2)
    assert got == [1, 2, 3, 4]
    assert [e.seq for e in EventLog.load("run_test_log")] == [0, 1, 2, 3, 4]
    assert "run_test_log" in EventLog.list_runs()
    assert (await log) is log


@pytest.mark.asyncio
async def test_cost_accounting(env):
    from backend.genebank.memory import MemoryGeneBank
    from backend.llm import MockLLM
    from backend.runner import RunManager

    class PricedMock(MockLLM):
        async def complete_json(self, task, system, user, schema, **kw):
            out = await super().complete_json(task, system, user, schema, **kw)
            await self._report_cost(0.001, f"llm:{task}", kw.get("context"))
            return out

    m = RunManager(llm=PricedMock(), genebank=MemoryGeneBank())
    run = await full_run(m, generations=1)
    costs = [e for e in m.eventlog(run.id).events if e.type == "cost_update"]
    assert costs and all(e.data["category"] == "llm" for e in costs)
    assert run.cost_usd_total == pytest.approx(costs[-1].data["total_usd"])
    assert run.cost_usd_total > 0.01


@pytest.mark.asyncio
async def test_mock_llm_generic_brief(env):
    from backend.llm import MockLLM
    from backend.seeding import seed_generation

    brief = Brief(product="Trail running shoe", brand="Northpeak (outdoor brand)")
    ads = await seed_generation(brief, "US", 10, {}, MockLLM(), run_id="r1")
    again = await seed_generation(brief, "US", 10, {}, MockLLM(), run_id="r1")
    assert len(ads) == 10
    assert [a.genome for a in ads] == [a.genome for a in again]  # deterministic
    assert any("shoe" in (a.script + a.headline).lower() or "Northpeak" in a.script for a in ads)
    assert len({a.genome.hook for a in ads}) > 3
