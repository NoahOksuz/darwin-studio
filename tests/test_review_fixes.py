"""Regression tests for the v2 review fixes — fully offline (MockLLM, memory gene bank unless noted)."""
from __future__ import annotations

import os

import asyncio
import json
import sys
import time

import pytest

from backend.models import AdStatus, BreederSettings, Brief, Event, Run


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


async def gated_run(m, generations=2, pop=4):
    run = await m.create_run(Brief(generations=generations, population_per_island=pop),
                             BreederSettings(auto_approve=False, auto_approve_research=True))
    await m.start(run.id)
    assert await m.wait_for_gate(run.id) == 0
    return run


async def wait_until(pred, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        await asyncio.sleep(0.005)
    raise TimeoutError("condition not reached")


def block_breeding(monkeypatch):
    """make_child waits on the returned event: children stay 'in flight' until it is set."""
    import backend.evolution as evo_mod

    gate = asyncio.Event()
    orig = evo_mod.make_child

    async def slow(*a, **k):
        await gate.wait()
        return await orig(*a, **k)

    monkeypatch.setattr(evo_mod, "make_child", slow)
    return gate


# --------------------------------------------------------------------------- engine
@pytest.mark.asyncio
async def test_veto_while_breeding_vetoes_children_and_lock_is_refused(env, monkeypatch):
    from backend.runner import ConflictError

    m = make_manager()
    run = await gated_run(m)
    gate = block_breeding(monkeypatch)
    assert await m.approve(run.id)
    await wait_until(lambda: m.evos[run.id].breeding)
    sel = [e.data for e in m.eventlog(run.id).events if e.type == "selection_done"]
    victim = next(i for d in sel for i in d["elites"])
    assert victim in await m.veto(run.id, victim, "changed my mind")
    with pytest.raises(ConflictError):
        await m.lock_gene(run.id, "cta", "x", "")
    with pytest.raises(ConflictError):  # finals refused while a generation is mid-flight
        await m.start_finals(run.id)
    gate.set()
    assert await m.wait_for_gate(run.id) == 1
    kids = [a for a in run.ads.values() if a.generation == 1 and victim in a.parents]
    assert kids, "the vetoed elite had children in flight"
    assert all(a.status == AdStatus.vetoed and a.killed_by == "human_veto" for a in kids)
    await m.set_settings(run.id, {"auto_approve": True})
    await m.wait(run.id, timeout=30)


@pytest.mark.asyncio
async def test_locked_gene_rewrites_elite_copy(env):
    m = make_manager()
    run = await gated_run(m)
    lock = "Find us by the fire at Ember & Oak"
    await m.lock_gene(run.id, "cta", lock, "brand mandate")
    await m.approve(run.id)
    assert await m.wait_for_gate(run.id) == 1
    elites = [a for a in run.ads.values() if a.generation == 1 and a.origin == "elite"]
    assert elites and all(a.genome.cta == lock for a in elites)
    for a in elites:
        src = run.ads[a.parents[0]]
        if src.genome.cta != lock:  # forced gene -> copy was rewritten, not copied verbatim
            assert "cta" in a.mutated_genes
            assert (a.headline, a.script) != (src.headline, src.script)
    await m.set_settings(run.id, {"auto_approve": True})
    await m.wait(run.id, timeout=30)


@pytest.mark.asyncio
async def test_late_rescue_of_old_ad_becomes_parent(env):
    m = make_manager()
    run = await gated_run(m, generations=3, pop=10)
    await m.approve(run.id)
    assert await m.wait_for_gate(run.id) == 1
    dead0 = next(a for a in run.ads.values() if a.generation == 0 and a.status == AdStatus.dead)
    await m.rescue(run.id, dead0.id, "graveyard pick")
    await m.approve(run.id)
    assert await m.wait_for_gate(run.id) == 2
    assert any(dead0.id in a.parents for a in run.ads.values() if a.generation == 2)
    await m.set_settings(run.id, {"auto_approve": True})
    await m.wait(run.id, timeout=30)


@pytest.mark.asyncio
async def test_veto_dead_ad_refused_and_reducer_keeps_autopsy(env):
    from backend.runner import ConflictError
    from backend.state import apply_event

    m = make_manager()
    run = await gated_run(m, pop=10)
    dead = next((a for a in run.ads.values() if a.status == AdStatus.dead), None)
    if dead is None:  # mock predators are deterministic per run id; make one dead ad ourselves
        a0 = next(iter(run.ads.values()))
        await m.logs[run.id].append("ad_killed", {"ad_id": a0.id, "generation": 0, "killed_by": "predator_truth",
                                                  "cause_of_death": "Truth predator: test"})
        dead = a0
    cause = dead.cause_of_death
    with pytest.raises(ConflictError):
        await m.veto(run.id, dead.id, "x")
    apply_event(run, Event(seq=9999, run_id=run.id, type="human_veto",
                           data={"ad_id": dead.id, "lineage_ad_ids": [], "reason": "x"}))
    assert run.ads[dead.id].status == AdStatus.dead and run.ads[dead.id].cause_of_death == cause
    await m.lock_gene(run.id, "cta", "", "")  # "" = unlock, never an empty forced gene
    assert "cta" not in run.brief.locked_genes
    ev = [e for e in m.eventlog(run.id).events if e.type == "human_lock_gene"][-1]
    assert ev.data["value"] is None
    await m.set_settings(run.id, {"auto_approve": True})
    await m.wait(run.id, timeout=30)


@pytest.mark.asyncio
async def test_cancel_flushes_pending_cost(env):
    m = make_manager()
    run = await gated_run(m)
    m.evos[run.id].add_cost(0.25, "llm:crowd")
    await m.start_finals(run.id)  # allowed at the gate; cancels the loop
    await asyncio.sleep(0.05)
    assert run.cost_usd_total == pytest.approx(0.25)
    fin = run.finals
    assert len(fin.finalist_ids) == 3 and all(run.ads[i].fitness for i in fin.finalist_ids)


@pytest.mark.asyncio
async def test_finished_run_is_immutable(env):
    from backend.runner import ConflictError

    m = make_manager()
    run = await m.create_run(Brief(generations=1, population_per_island=4), BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=30)
    await m.start_finals(run.id)
    await m.finish(run.id)
    n = len(m.eventlog(run.id).events)
    aid = next(iter(run.ads))
    for coro in (m.rescue(run.id, aid), m.veto(run.id, aid), m.lock_gene(run.id, "cta", "x"),
                 m.set_settings(run.id, {"selection_pressure": 0.1}), m.import_brox(run.id, "A: appeal 4/5"),
                 m.render(run.id), m.start_finals(run.id), m.finish(run.id)):
        with pytest.raises(ConflictError):
            await coro
    await m.genebank_query("hooks_japan_not_uk", None, run.id)
    await m.genebank_query("hooks_japan_not_uk")  # no run_id: never logged anywhere
    await m.export_finals(run.id)
    assert len(m.eventlog(run.id).events) == n


@pytest.mark.asyncio
async def test_resume_after_restart(env):
    m1 = make_manager()
    run = await gated_run(m1)
    m1._stop_evolution(run.id)  # "server dies" at the gate
    await asyncio.sleep(0.02)
    m2 = make_manager()
    r2 = await m2.get(run.id)
    assert r2.status == "awaiting_approval"
    assert await m2.wait_for_gate(run.id) == 0
    assert await m2.approve(run.id)
    assert await m2.wait_for_gate(run.id) == 1
    # now die mid-breed of gen 1 -> after commit of gen 0 the next start resumes / or errors cleanly
    await m2.set_settings(run.id, {"auto_approve": True})
    await m2.wait(run.id, timeout=30)


@pytest.mark.asyncio
async def test_interrupted_mid_generation_is_marked_error(env, monkeypatch):
    m1 = make_manager()
    run = await gated_run(m1)
    gate = block_breeding(monkeypatch)
    await m1.approve(run.id)
    await wait_until(lambda: m1.evos[run.id].breeding)
    m1._stop_evolution(run.id)
    await asyncio.sleep(0.02)
    gate.set()
    m2 = make_manager()
    r2 = await m2.get(run.id)
    assert r2.status == "error"
    assert "fork from generation 0" in m2.eventlog(run.id).events[-1].data["message"]


@pytest.mark.asyncio
async def test_votes_dedupe_survives_restart(env):
    m = make_manager()
    run = await m.create_run(Brief(generations=1, population_per_island=4), BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=30)
    await m.start_finals(run.id)
    assert (await m.vote("A", "phone-1"))["ok"]
    m2 = make_manager()
    await m2.get(run.id)
    res = await m2.vote("B", "phone-1")
    assert not res["ok"] and res["duplicate"] and res["label"] == "A"


@pytest.mark.asyncio
async def test_mirofish_cold_cache_sets_up_in_background(env, monkeypatch):
    monkeypatch.setenv("MIROFISH_URL", "http://mirofish.invalid")
    from backend.config import reload_settings

    reload_settings()
    import backend.evolution as evo_mod

    class FakeMF:
        label = "Simulated crowd (MiroFish)"

        def __init__(self):
            self.started, self.evaluated = [], 0
            self.last_setup_error = {}

        async def available(self):
            return True

        def is_warm(self, island, brief):
            return False

        def warm_in_background(self, island, brief):
            self.started.append(island)
            return True

        async def evaluate(self, *a, **k):
            self.evaluated += 1
            raise AssertionError("must not evaluate on a cold cache")

    fake = FakeMF()
    monkeypatch.setattr(evo_mod.Evolution, "_get_mirofish", lambda self: fake)
    m = make_manager()
    run = await m.create_run(Brief(generations=1, population_per_island=3), BreederSettings(auto_approve=True, auto_approve_research=True, judge="auto"))
    await m.start(run.id)
    await m.wait(run.id, timeout=30)
    jd = [e.data for e in m.eventlog(run.id).events if e.type == "judging_done"]
    assert len(jd) == 3 and all(d["judge_kind"] == "local_crowd" and d["fallback_used"] for d in jd)
    assert all("background" in d["note"] for d in jd)
    assert sorted(fake.started) == sorted(run.brief.islands) and fake.evaluated == 0


def test_predator_mock_fallback_labelled_sync(env):
    from backend.llm import MockLLM
    from backend.models import Ad, Genome
    from backend.predators import MOCK_FALLBACK_TAG, screen

    class Failing(MockLLM):
        async def complete_json(self, *a, **k):
            out = await super().complete_json(*a, **k)
            out["_mock_fallback"] = True
            return out

    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="made with oat milk",
               cta="Pop in", audience_lens="x")
    ad = Ad(run_id="r", generation=0, island="UK", genome=g, headline="Warm", script="Warm cup.", species_name="S s")
    out = asyncio.run(screen([ad], Brief(), Failing()))
    assert out and all(reason.startswith(MOCK_FALLBACK_TAG) for _, _, _, reason in out)
    assert all("unscreened" in r for _, _, v, r in out if v == "pass")


# --------------------------------------------------------------------------- honesty
def test_fixture_brox_import_never_becomes_fitness(env):
    from backend.judges.brox import parse_import
    from backend.models import SOURCE_LABELS, Ad, Finals, Genome
    from backend.state import apply_event

    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="x")
    run = Run(brief=Brief())
    ad = Ad(run_id=run.id, generation=0, island="UK", genome=g, headline="H", script="S", species_name="S s",
            fitness={"local_crowd": 0.5})
    run.ads[ad.id] = ad
    run.finals = Finals(finalist_ids=[ad.id], labels={"A": ad.id}, votes={"A": 0}, voting_open=True)
    rs, warns = parse_import("# TEST FIXTURE\nA (UK): appeal 4.2/5, intent 3.8/5", run)
    assert rs and all(r.simulated and r.judge == SOURCE_LABELS["brox_test"] for r in rs)
    apply_event(run, Event(seq=1, run_id=run.id, type="finals_imported",
                           data={"reactions": [r.model_dump(mode="json") for r in rs], "source": "manual"}))
    assert "brox" not in run.ads[ad.id].fitness and not run.finals.brox_imported


def test_custom_cypher_errors_do_not_disable_turingdb():
    from backend.genebank import ResilientGeneBank
    from backend.genebank.memory import MemoryGeneBank

    class Primary:
        name = "turingdb"

        async def query(self, name, cypher=None):
            raise RuntimeError("syntax error near RETURN")

    rb = ResilientGeneBank(Primary(), MemoryGeneBank())
    for _ in range(5):
        res = asyncio.run(rb.query("custom", "MATCH (n:Ad RETURN n"))
        assert "syntax error" in res["error"]
    assert rb.primary is not None and rb.name == "turingdb"


def test_turing_fork_does_not_rehome_parent_ads():
    pytest.importorskip("turingdb")
    import shutil
    import tempfile
    import uuid

    from backend.genebank import turing as T
    from backend.models import Ad, Genome

    # the conftest session dir is removed at exit; a bare mkdtemp here leaked ~1 GB per run into tmpfs /tmp
    d = T.open_embedded_dir() or os.environ.get("TURINGDB_DIR") or tempfile.mkdtemp(prefix="darwin_tdb_fix_")
    bank = T.TuringGeneBank(d, graph="t_" + uuid.uuid4().hex[:8])
    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="x")
    parent = Run(brief=Brief())
    for i in range(3):
        a = Ad(run_id=parent.id, generation=0, island="UK", genome=g.model_copy(update={"hook": f"h{i}"}),
               headline="H", script="S", species_name="S s", fitness={"local_crowd": 0.1 * i})
        parent.ads[a.id] = a
    asyncio.run(bank.commit_generation(parent, 0, "UK"))
    fork = Run(brief=Brief(), parent_run_id=parent.id, forked_from_generation=0)
    for a in parent.ads.values():
        c = a.model_copy(deep=True)
        c.run_id = fork.id
        c.status = AdStatus.vetoed  # fork-side changes must not leak into the parent's nodes
        fork.ads[c.id] = c
    kid = Ad(run_id=fork.id, generation=1, island="UK", genome=g, headline="H", script="S", species_name="S s",
             parents=[next(iter(parent.ads))], origin="mutation")
    fork.ads[kid.id] = kid
    asyncio.run(bank.commit_generation(fork, 1, "UK"))
    q = "MATCH (a:Ad) WHERE a.run_id = $run AND a.generation = 0 RETURN count(a) AS n"
    rows, _ = bank._read(q, {"run": parent.id})
    assert rows[0]["n"] == 3
    rows, _ = bank._read(q, {"run": fork.id})
    assert rows[0]["n"] == 0
    rows, _ = bank._read("MATCH (a:Ad) WHERE a.run_id = $run RETURN a.status AS s", {"run": parent.id})
    assert all(r["s"] == "alive" for r in rows)
    if not T.open_embedded_dir() == d:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------- media
def test_fal_billed_failures_keep_the_charge(tmp_path, monkeypatch):
    from backend.models import Ad, Genome
    from backend.render import fal_render

    class FalClientTimeoutError(Exception):
        pass

    class Fake:
        def __init__(self):
            self.calls = 0
            self.mode = "timeout"

        async def subscribe_async(self, model, arguments, headers=None, client_timeout=None):
            self.calls += 1
            if self.mode == "timeout":
                raise FalClientTimeoutError("client timeout")
            return {"images": [{"url": "https://v3.fal.media/files/x/out.png", "content_type": "image/png"}]}

    fake = Fake()
    monkeypatch.setitem(sys.modules, "fal_client", fake)
    monkeypatch.setenv("FAL_KEY", "test-not-a-real-key")
    monkeypatch.setenv("FAL_BUDGET_USD", "5")

    async def bad_download(url, dest):
        raise OSError("cdn down")

    monkeypatch.setattr(fal_render, "_download", bad_download)
    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(fal_render.asyncio, "sleep", no_sleep)
    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="x")
    ad = Ad(id="ad_fal1", run_id="r", generation=0, island="UK", genome=g, headline="H", script="S", species_name="S s")
    run_dir = tmp_path / "run_t"
    a1 = asyncio.run(fal_render.render_key_image(ad, Brief(), run_dir))
    assert a1.model.startswith("placeholder")
    spent1 = json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"]
    assert spent1 > 0  # timed-out queued job still bills: no refund
    fake.mode = "ok"
    a2 = asyncio.run(fal_render.render_key_image(ad, Brief(), run_dir))
    spent2 = json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"]
    assert spent2 == pytest.approx(2 * spent1) and a2.cost_usd > 0 and a2.url.startswith("https://")


# --------------------------------------------------------------------------- API
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    for k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "MIROFISH_URL", "FIRECRAWL_API_KEY", "DARWIN_ADMIN_TOKEN"):
        monkeypatch.setenv(k, "")
    from backend.config import reload_settings

    reload_settings()
    import backend.runner as runner_mod
    from backend.genebank.memory import MemoryGeneBank
    from backend.llm import MockLLM

    monkeypatch.setattr(runner_mod, "manager", runner_mod.RunManager(llm=MockLLM(), genebank=MemoryGeneBank()))
    from fastapi.testclient import TestClient

    from backend.app import app

    with TestClient(app) as c:
        yield c
    reload_settings()


def test_api_conflicts_bounds_static_and_token(client, tmp_path, monkeypatch):
    rid = client.post("/api/runs", json={"brief": {"population_per_island": 3, "generations": 1}}).json()["run_id"]
    r = client.post(f"/api/runs/{rid}/approve", json={})
    assert r.status_code == 409 and r.json()["ok"] is False
    big = {"brief": {"population_per_island": 100000, "generations": 1000}}
    assert client.post("/api/runs", json=big).status_code == 400
    # only assets are served from runs/
    (tmp_path / "runs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "runs" / "server.log").write_text("secret ip log")
    adir = tmp_path / "runs" / rid / "assets"
    adir.mkdir(parents=True)
    (adir / "x.svg").write_text("<svg/>")
    (tmp_path / "runs" / rid / "events.jsonl").write_text("")
    assert client.get("/runs/server.log").status_code == 404
    assert client.get(f"/runs/{rid}/events.jsonl").status_code == 404
    assert client.get(f"/runs/{rid}/assets/x.svg").status_code == 200
    # CORS: foreign origins get no allow-origin header
    pre = client.options("/api/runs", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert pre.headers.get("access-control-allow-origin") != "*"
    # presenter token
    monkeypatch.setenv("DARWIN_ADMIN_TOKEN", "s3cret")
    assert client.post("/api/runs", json={}).status_code == 401
    assert client.post("/api/runs", json={}, headers={"X-Darwin-Token": "s3cret"}).status_code == 200
    assert client.post("/api/vote", json={"label": "A", "voter_id": "p"}).status_code == 409  # public, no vote open
