"""TuringDB gene bank tests — real embedded TuringDB in a temp dir, fully offline.

Only one embedded engine can exist per process, so all tests share one engine (module fixture)
and isolate themselves with a unique graph name each.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import uuid

import pytest

pytest.importorskip("turingdb")

from backend.genebank import turing as T  # noqa: E402
from backend.genebank.turing import TuringGeneBank  # noqa: E402
from backend.models import Ad, AdStatus, Brief, Event, Finals, Genome, Run  # noqa: E402

_TMP: list[str] = []


@pytest.fixture(scope="module")
def data_dir():
    # Only one embedded engine per process and it can never be closed: reuse an open one, else open it in a
    # temp dir that is NOT deleted at module teardown (other modules, e.g. test_genebank_research, reuse it).
    existing = T.open_embedded_dir() or os.environ.get("TURINGDB_DIR")  # conftest: session dir, removed at exit
    if existing:
        yield existing
        return
    d = tempfile.mkdtemp(prefix="darwin_tdb_test_")
    _TMP.append(d)
    yield d


@pytest.fixture(scope="session", autouse=True)
def _cleanup_tmp():
    yield
    for d in _TMP:
        shutil.rmtree(d, ignore_errors=True)


def new_bank(data_dir: str) -> TuringGeneBank:
    return TuringGeneBank(data_dir, graph="t_" + uuid.uuid4().hex[:8])


def run_(coro):
    return asyncio.run(coro)


BASE = dict(angle="warmth", emotion="cosy", format="story", visual_motif="steam over a cup",
            claim="made with oat milk", cta="Visit today", audience_lens="commuters")


def mk_ad(run_id, gen, island, hook, *, status="alive", killed_by=None, fit=0.5, parents=(), **genes):
    g = {**BASE, "hook": hook, **genes}
    cause = None
    if killed_by:
        cause = "predator: banned claim" if killed_by.startswith("predator") else "outcompeted"
    return Ad(run_id=run_id, generation=gen, island=island, genome=Genome(**g), headline=f"{hook}!",
              script=f"{hook}. A warm cup.", species_name="Espresso testus", status=AdStatus(status),
              killed_by=killed_by, cause_of_death=cause, fitness={"local_crowd": fit},
              parents=list(parents), origin="crossover" if parents else "seed")


def build_run() -> tuple[Run, dict[str, Ad]]:
    run = Run(brief=Brief())
    ads = {}

    def add(key, ad):
        ads[key] = ad
        run.ads[ad.id] = ad

    # gen 0
    add("uk_a", mk_ad(run.id, 0, "UK", "Cold platform, warm hands", fit=0.7))
    add("uk_b", mk_ad(run.id, 0, "UK", "Kanpai to winter", status="dead", killed_by="predator_truth", fit=0.0,
                      claim="boosts immunity"))
    add("uk_c", mk_ad(run.id, 0, "UK", "Spice up the commute", status="dead", killed_by="selection", fit=0.2))
    add("jp_a", mk_ad(run.id, 0, "Japan", "Kanpai to winter", fit=0.8))
    add("jp_b", mk_ad(run.id, 0, "Japan", "Quiet first sip", fit=0.6))
    add("us_a", mk_ad(run.id, 0, "US", "Big cozy energy", fit=0.65))
    return run, ads


def add_gen1(run: Run, ads: dict[str, Ad]) -> None:
    def add(key, ad):
        ads[key] = ad
        run.ads[ad.id] = ad

    add("uk_1", mk_ad(run.id, 1, "UK", "Cold platform, warm hands", fit=0.75, parents=[ads["uk_a"].id],
                      cta="Pop in on the way"))
    add("uk_2", mk_ad(run.id, 1, "UK", "Cold platform, warm hands", fit=0.72, parents=[ads["uk_a"].id]))
    add("jp_1", mk_ad(run.id, 1, "Japan", "Kanpai to winter", fit=0.85, parents=[ads["jp_a"].id, ads["jp_b"].id]))
    add("jp_2", mk_ad(run.id, 1, "Japan", "Kanpai to winter", fit=0.81, parents=[ads["jp_a"].id]))
    add("us_1", mk_ad(run.id, 1, "US", "Big cozy energy", fit=0.7, parents=[ads["us_a"].id]))


@pytest.fixture(scope="module")
def populated(data_dir):
    bank = new_bank(data_dir)
    run, ads = build_run()
    hashes0 = [run_(bank.commit_generation(run, 0, isl)) for isl in ("UK", "Japan", "US")]
    add_gen1(run, ads)
    run.finals = Finals(finalist_ids=[ads["jp_1"].id])
    hashes1 = [run_(bank.commit_generation(run, 1, isl)) for isl in ("UK", "Japan", "US")]
    return bank, run, ads, hashes0, hashes1


def test_commit_two_generations_one_change_each(populated):
    bank, run, ads, h0, h1 = populated
    assert len(set(h0)) == 1 and len(set(h1)) == 1, (h0, h1)
    assert h0[0] != h1[0]
    assert not h0[0].startswith("local:")
    stats = bank.stats()
    assert stats["Ad"] == len(ads)
    assert stats["Run"] == 1 and stats["Generation"] == 2
    # Generation.commit property is filled lazily for earlier generations + commit_for works
    assert bank.commit_for(run.id, 0) == h0[0]
    assert bank.commit_for(run.id, 1) == h1[0]
    # the gen-0 hash is also stored on the Generation node (lazily, in the gen-1 change)
    r = run_(bank.query("custom", "MATCH (g:Generation) WHERE g.generation = 0 RETURN g.commit AS hash"))
    assert r["rows"] == [{"hash": h0[0]}], r


def test_priors_non_empty(populated):
    bank, *_ = populated
    pri = run_(bank.priors("UK"))
    assert "hook" in pri and pri["hook"]
    top = pri["hook"][0]
    assert top["value"] == "Cold platform, warm hands" and top["win_rate"] == 1.0 and top["n"] == 3
    killed = [v for v in pri["hook"] if v["value"] == "Kanpai to winter"][0]
    assert killed["win_rate"] == 0.0
    jp = run_(bank.priors("Japan", audience="commuters"))
    assert jp["hook"][0]["value"] == "Kanpai to winter"
    assert run_(bank.priors("Atlantis")) == {}


def test_time_travel_gen0_commit_shows_gen0_only(populated):
    bank, run, ads, h0, h1 = populated
    at0 = bank.ads_at(h0[0], run.id)
    assert at0 and {r["generation"] for r in at0} == {0}
    assert len(at0) == 6
    head = bank.ads_at(None, run.id)
    assert {r["generation"] for r in head} == {0, 1}
    # finalist fate only exists after gen 1
    jp1 = ads["jp_1"].id
    assert [r["fate"] for r in head if r["id"] == jp1] == ["finalist"]
    d = bank.diff_commits(h0[0], h1[0], run.id)
    assert len(d["added"]) == 5 and d["removed"] == []


def test_fork_returns_pseudo_branch(populated):
    bank, run, ads, h0, h1 = populated
    br = run_(bank.fork(run.id, 0, "run_child"))
    assert br == f"fork:run_child@{h0[0]}"
    assert run_(bank.fork(run.id, 99, "run_x")) is None


def test_diff_islands_split(populated):
    bank, run, *_ = populated
    d = run_(bank.diff_islands(run.id, "UK", "Japan"))
    assert d["generation"] == 1 and "MATCH" in d["cypher"] and d["backend"] == "turingdb"
    assert d["genes"]["hook"]["split"] is True
    assert d["genes"]["hook"]["a_top"][0] == "Cold platform, warm hands"
    assert d["genes"]["hook"]["b_top"][0] == "Kanpai to winter"
    assert d["genes"]["emotion"]["split"] is False


def test_named_queries(populated):
    bank, run, ads, *_ = populated
    r = run_(bank.query("hooks_japan_not_uk"))
    assert r["backend"] == "turingdb" and r["ms"] >= 0 and "MATCH" in r["cypher"]
    assert [row["hook"] for row in r["rows"]] == ["Kanpai to winter"]
    assert r["rows"][0]["uk_deaths"] == 1
    r = run_(bank.query("deadliest_claims"))
    assert r["rows"] and r["rows"][0]["claim"] == "boosts immunity"
    r = run_(bank.query("lineage_of_winner"))
    assert r["rows"] and r["rows"][0]["winner"] == ads["jp_1"].id
    assert {row["ancestor"] for row in r["rows"]} == {ads["jp_a"].id, ads["jp_b"].id}
    r = run_(bank.query("top_genes_by_island"))
    assert r["rows"]
    r = run_(bank.query("custom", "MATCH (a:Ad) RETURN count(a) AS n"))
    assert r["rows"] == [{"n": len(ads)}]
    r = run_(bank.query("custom", "MATCH (a:Ad) DETACH DELETE a"))
    assert "error" in r and r["rows"] == []
    r = run_(bank.query("nope"))
    assert "error" in r
    r = run_(bank.query("custom", "THIS IS NOT CYPHER"))
    assert "error" in r  # never raises


def test_seed_docs_and_export(populated):
    bank, *_ = populated
    n = run_(bank.add_seed_docs([
        {"kind": "review", "text": "Warm hands on a cold platform, best latte in town", "island": "UK",
         "source": "synthetic sample (offline)"},
        {"kind": "competitor_ad", "text": "Matcha frost season is here", "island": "Japan"},
        {"kind": "review", "text": ""},
    ]))
    assert n == 2
    r = run_(bank.query("custom", "MATCH (d:Review)-[e:SIMILAR_TO]->(g:Gene) RETURN g.value AS v, e.shared AS s"))
    assert any(row["v"] == "Cold platform, warm hands" for row in r["rows"])
    txt = run_(bank.export_seed_material(Brief(), "UK"))
    assert "best latte in town" in txt and "Matcha frost" not in txt
    assert "Gene bank memory for UK" in txt and "Cold platform" in txt


def test_record_event_path_and_ingest(data_dir):
    bank = new_bank(data_dir)
    run, ads = build_run()
    rid = run.id
    evs = [Event(seq=0, run_id=rid, type="run_started", data={"run": run.model_dump(mode="json", exclude={"ads"})})]
    for ad in ads.values():
        born = ad.model_copy(update={"status": AdStatus.alive, "killed_by": None, "cause_of_death": None})
        evs.append(Event(seq=len(evs), run_id=rid, type="ad_born", data={"ad": born.model_dump(mode="json")}))
    evs.append(Event(seq=len(evs), run_id=rid, type="predator_verdict",
                     data={"ad_id": ads["uk_b"].id, "predator": "predator_truth", "verdict": "kill",
                           "reason": "health claim"}))
    evs.append(Event(seq=len(evs), run_id=rid, type="ad_killed",
                     data={"ad_id": ads["uk_b"].id, "generation": 0, "killed_by": "predator_truth",
                           "cause_of_death": "health claim"}))
    evs.append(Event(seq=len(evs), run_id=rid, type="ad_culled",
                     data={"ad_id": ads["uk_c"].id, "generation": 0, "cause_of_death": "outcompeted"}))
    evs.append(Event(seq=len(evs), run_id=rid, type="ad_scored",
                     data={"ad_id": ads["jp_a"].id, "fitness": {"local_crowd": 0.9},
                           "reaction": {"ad_id": ads["jp_a"].id, "judge": "Simulated panel (LLM fallback)",
                                        "judge_kind": "local_crowd", "score": 0.9, "quote": "So calm!",
                                        "persona": "Aiko, 29", "simulated": True}}))
    evs.append(Event(seq=len(evs), run_id=rid, type="generation_committed",
                     data={"generation": 0, "commits": {}}))
    for ev in evs:
        run_(bank.record_event(ev))
    run_(bank.record_event(Event(seq=99, run_id=rid, type="run_finished", data={"winner_id": ads["jp_a"].id})))
    rows = run_(bank.query("custom", "MATCH (a:Ad) RETURN a.id AS id, a.fate AS fate, a.fitness AS f"))["rows"]
    fates = {r["id"]: r["fate"] for r in rows}
    assert fates[ads["uk_b"].id] == "killed_predator"
    assert fates[ads["uk_c"].id] == "culled"
    assert fates[ads["jp_a"].id] == "finalist"
    k = run_(bank.query("custom", "MATCH (a:Ad)-[:KILLED_BY]->(r:Reaction) RETURN r.quote AS q"))["rows"]
    assert k == [{"q": "health claim"}]
    q = run_(bank.query("custom", "MATCH (r:Reaction)-[:CITES]->(q:Quote) RETURN q.text AS t, r.simulated AS s"))
    assert q["rows"] == [{"t": "So calm!", "s": True}]
    # idempotent re-ingest (backfill path): same ids -> no duplicate nodes
    bank2 = TuringGeneBank(data_dir, graph=bank.graph)
    bank2.ingest_events(evs)
    assert bank2.stats()["Ad"] == len(ads)
    assert bank2.stats()["Gene"] == bank.stats()["Gene"]


def test_bulk_chunking_large_generation(data_dir):
    bank = new_bank(data_dir)
    run = Run(brief=Brief())
    for i in range(240):  # big rows -> several < 1 MiB requests
        ad = mk_ad(run.id, 0, ["UK", "Japan", "US"][i % 3], f"hook {i} " + "x" * 3000, fit=i / 240)
        run.ads[ad.id] = ad
    h = run_(bank.commit_generation(run, 0, "UK"))
    assert not h.startswith("local:")
    assert bank.stats()["Ad"] == 240


def test_strict_mode_raises_and_default_degrades(data_dir):
    bank = new_bank(data_dir)
    r = run_(bank.query("custom", "MATCH (a:Ad RETURN broken"))
    assert "error" in r and r["rows"] == []
    strict = TuringGeneBank(data_dir, graph=bank.graph, strict=True)
    with pytest.raises(Exception):
        run_(strict.query("custom", "MATCH (a:Ad RETURN broken"))
    assert run_(strict.priors("UK")) == {}  # empty graph is not an error


def test_research_named_queries_on_graph_without_research(populated):
    """v2 named queries exist and are harmless on a graph that has no research (legacy runs)."""
    bank, *_ = populated
    for name in ("winning_insights", "insights_by_island"):
        r = run_(bank.query(name))
        assert "error" not in r and r["rows"] == [] and "Finding" in r["cypher"] and r["ms"] >= 0
        assert r["title"]
    assert run_(bank.prior_insights("UK")) == []
    assert "Prior insights" not in run_(bank.export_seed_material(Brief(), "UK"))
    assert {"Idea", "Finding", "Source", "Competitor", "IslandProfile"} <= set(bank.stats())


def test_priors_idea_filter_no_bleed(populated):
    """CONTRACT §12: idea-specific gene values only come from runs of the same idea."""
    bank, run, *_ = populated
    same = run_(bank.priors("UK", idea=run.brief.idea))
    assert same.get("hook") and same["hook"][0]["value"] == "Cold platform, warm hands"
    other = run_(bank.priors("UK", idea="a completely different product"))
    assert not any(k in other for k in ("hook", "angle", "claim", "cta", "visual_motif"))
    assert other.get("emotion") == run_(bank.priors("UK")).get("emotion")
