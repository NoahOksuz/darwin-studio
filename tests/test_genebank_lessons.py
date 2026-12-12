"""v3 cross-idea memory (CONTRACT §9): Lesson nodes, prior_lessons, cross_idea_stats, graph view.

Real embedded TuringDB (one engine per process, conftest's TURINGDB_DIR; each fixture uses its own graph) plus
the JSON MemoryGeneBank fed the same events. Fully offline.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import uuid

import pytest

from backend.genebank import ResilientGeneBank
from backend.genebank.memory import MemoryGeneBank
from backend.models import Ad, AdStatus, Brief, Event, Finding, Genome, Lesson, ResearchDossier, Run

TAG = uuid.uuid4().hex[:6]
IDEA1 = f"A London café launching a winter latte {TAG}"
IDEA2 = f"A Tokyo bike shop launching an e-bike {TAG}"
BASE = dict(hook="h", angle="a", emotion="nostalgic", format="story", visual_motif="v", claim="c", cta="Visit",
            audience_lens="commuters")


def run_(coro):
    return asyncio.run(coro)


def mk_ad(run: Run, gen: int, island: str, *, emotion: str, fmt: str = "story", status="alive", killed_by=None,
          lessons_used=(), inspired=(), parents=()) -> Ad:
    g = Genome(**{**BASE, "hook": f"hook {len(run.ads)} {run.id}", "emotion": emotion, "format": fmt})
    a = Ad(run_id=run.id, generation=gen, island=island, genome=g, headline=f"Headline {len(run.ads)}",
           script="s", species_name="Latte testus", status=AdStatus(status), killed_by=killed_by,
           cause_of_death="dead" if killed_by else None, fitness={"local_crowd": 0.6 if status == "alive" else 0.2},
           lessons_used=list(lessons_used), inspired_by=list(inspired), parents=list(parents))
    run.ads[a.id] = a
    return a


def scenario():
    """run1 (IDEA1, UK+Japan): nostalgic wins in the UK (2/3), urgent dies; lessons UK/Japan/global.
    run2 (IDEA2, UK+US): its ads use run1's UK lesson; it learns one lesson of its own."""
    r1 = Run(brief=Brief(idea=IDEA1, islands=["UK", "Japan"]), created_at=1000.0)
    r1.research = ResearchDossier(idea=IDEA1, provider="synthetic", findings=[
        Finding(id=f"fnd_{TAG}_1", island="UK", category="culture", provider="synthetic", text="Nostalgia sells")])
    a1 = mk_ad(r1, 0, "UK", emotion="Nostalgic", inspired=[f"fnd_{TAG}_1"])
    a2 = mk_ad(r1, 0, "UK", emotion="nostalgic")
    a3 = mk_ad(r1, 0, "UK", emotion="nostalgic", status="dead", killed_by="selection")
    a4 = mk_ad(r1, 0, "UK", emotion="urgent", fmt="demo", status="dead", killed_by="predator_truth")
    j1 = mk_ad(r1, 0, "Japan", emotion="calm")
    j2 = mk_ad(r1, 0, "Japan", emotion="hype", status="dead", killed_by="selection")
    l_uk = Lesson(id=f"lsn_{TAG}_uk", run_id=r1.id, idea=IDEA1, island="UK", polarity="works",
                  text="UK: nostalgic warmth beats urgency", gene_key="emotion", gene_value="nostalgic",
                  wins=2, total=3, evidence_ad_ids=[a1.id, a2.id, a3.id])
    l_dup = Lesson(id=f"lsn_{TAG}_uk2", run_id=r1.id, idea=IDEA1, island="UK", polarity="works",
                   text="UK: nostalgic warmth beats urgency!", wins=1, total=1, evidence_ad_ids=[a1.id])
    l_jp = Lesson(id=f"lsn_{TAG}_jp", run_id=r1.id, idea=IDEA1, island="Japan", polarity="fails",
                  text="Japan: hype dies, calm ritual survives", gene_key="emotion", gene_value="hype",
                  wins=0, total=1, evidence_ad_ids=[j2.id])
    l_gl = Lesson(id=f"lsn_{TAG}_gl", run_id=r1.id, idea=IDEA1, island=None, polarity="fails",
                  text="Unverifiable claims get killed by the truth predator", wins=0, total=1,
                  evidence_ad_ids=[a4.id], source="synthetic")
    r1.lessons = [l_uk, l_dup, l_jp, l_gl]
    r2 = Run(brief=Brief(idea=IDEA2, islands=["UK", "US"]), created_at=2000.0)
    r2.prior_lessons = [l_uk, l_gl]
    b1 = mk_ad(r2, 0, "UK", emotion="nostalgic", fmt="Story", lessons_used=[l_uk.id])
    b2 = mk_ad(r2, 0, "US", emotion="bold", status="dead", killed_by="selection", lessons_used=[l_gl.id])
    l_r2 = Lesson(id=f"lsn_{TAG}_r2", run_id=r2.id, idea=IDEA2, island="UK", polarity="works",
                  text="Run two lesson that must be excluded for run two", wins=1, total=1, evidence_ad_ids=[b1.id])
    r2.lessons = [l_r2]
    return r1, r2, {"a1": a1, "a2": a2, "a3": a3, "a4": a4, "j1": j1, "j2": j2, "b1": b1, "b2": b2}


def events_for(run: Run) -> list[Event]:
    evs: list[Event] = []

    def e(t, **data):
        evs.append(Event(seq=len(evs), run_id=run.id, type=t, data=data, ts=run.created_at + len(evs)))

    e("run_started", run=run.model_dump(mode="json", exclude={"ads", "research", "lessons", "prior_lessons"}))
    if run.prior_lessons:
        e("prior_lessons_loaded", lessons=[l.model_dump(mode="json") for l in run.prior_lessons],
          cross_idea_stats={}, ms=1.0, backend="test")
    if run.research:
        e("research_started", idea=run.brief.idea, islands=run.brief.islands, provider="synthetic", plan=[])
        for f in run.research.findings:
            e("research_finding", finding=f.model_dump(mode="json"))
    for a in run.ads.values():
        e("ad_born", ad=a.model_copy(update={"status": AdStatus.alive, "killed_by": None,
                                             "cause_of_death": None}).model_dump(mode="json"))
    for a in run.ads.values():
        if a.killed_by == "selection":
            e("ad_culled", ad_id=a.id, generation=0, cause_of_death="outcompeted")
        elif a.killed_by:
            e("ad_killed", ad_id=a.id, generation=0, killed_by=a.killed_by, cause_of_death="claim")
    for isl in run.brief.islands:
        alive = [a.id for a in run.ads.values() if a.island == isl and a.status == AdStatus.alive]
        e("selection_done", generation=0, island=isl, elites=alive, parents=[], culled=[])
    e("generation_committed", generation=0, commits={})
    e("lessons_learned", lessons=[l.model_dump(mode="json") for l in run.lessons], commit="x")
    return evs


def check_graph(g: dict, backend: str) -> None:
    assert g["backend"] == backend and g["ms"] >= 0 and isinstance(g["cypher"], str) and g["cypher"]
    ids = [n["id"] for n in g["nodes"]]
    assert len(ids) == len(set(ids))
    idset = set(ids)
    for n in g["nodes"]:
        assert set(n) == {"id", "type", "label", "props"} and n["id"].startswith(n["type"] + ":")
        assert isinstance(n["label"], str)
        assert all(not isinstance(v, str) or len(v) <= 300 for v in n["props"].values())
    for e in g["edges"]:
        assert e["source"] in idset and e["target"] in idset, e
    counts: dict[str, int] = {}
    for n in g["nodes"]:
        counts[n["type"]] = counts.get(n["type"], 0) + 1
    assert g["counts"] == counts


def edge_set(g: dict, t: str) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in g["edges"] if e["type"] == t}


# --------------------------------------------------------------------------- #
# TuringDB: API path (commit_generation + commit_lessons)
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def data_dir():
    pytest.importorskip("turingdb")
    from backend.genebank import turing as T

    yield T.open_embedded_dir() or os.environ.get("TURINGDB_DIR") or tempfile.mkdtemp(prefix="darwin_tdb_test_")


@pytest.fixture(scope="module")
def two_runs(data_dir):
    from backend.genebank.turing import TuringGeneBank

    bank = TuringGeneBank(data_dir, graph="l_" + uuid.uuid4().hex[:8])
    r1, r2, ads = scenario()
    l1, l2 = r1.lessons, r2.lessons
    r1.lessons, r2.lessons = [], []  # lessons are distilled after the final generation
    run_(bank.commit_research(r1))
    h1 = run_(bank.commit_generation(r1, 0, "UK"))
    r1.lessons = l1
    hl = run_(bank.commit_lessons(r1, l1))
    hl_again = run_(bank.commit_lessons(r1, l1))
    run_(bank.commit_generation(r2, 0, "UK"))  # writes b1-[:USED_LESSON]->lesson + RECALLED
    r2.lessons = l2
    hl2 = run_(bank.commit_lessons(r2, l2))
    return bank, r1, r2, ads, (h1, hl, hl_again, hl2)


def test_commit_lessons_one_change(two_runs):
    bank, r1, r2, ads, (h1, hl, hl_again, hl2) = two_runs
    assert hl and not hl.startswith("local:") and hl != h1 and hl_again == hl and hl2 != hl
    q = lambda c: run_(bank.query("custom", c))["rows"]  # noqa: E731
    assert bank.stats()["Lesson"] == 5
    learned = q("MATCH (r:Run)-[:LEARNED]->(l:Lesson) RETURN r.id AS r, l.lid AS l")
    assert {(x["r"], x["l"]) for x in learned} == {(l.run_id, l.id) for l in r1.lessons + r2.lessons}
    about = {(x["l"], x["i"]) for x in q("MATCH (l:Lesson)-[:ABOUT]->(i:Island) RETURN l.lid AS l, i.name AS i")}
    assert (f"lsn_{TAG}_jp", "Japan") in about
    assert {i for l, i in about if l == f"lsn_{TAG}_gl"} == {"UK", "Japan"}  # global -> every island of its run
    ev = q(f"MATCH (l:Lesson)-[:EVIDENCED_BY]->(a:Ad) WHERE l.lid = 'lsn_{TAG}_uk' RETURN a.id AS a")
    assert {x["a"] for x in ev} == {ads["a1"].id, ads["a2"].id, ads["a3"].id}
    gene = q("MATCH (l:Lesson)-[:ABOUT_GENE]->(g:Gene) RETURN l.lid AS l, g.gid AS g")
    assert {(x["l"], x["g"]) for x in gene} == {(f"lsn_{TAG}_uk", "emotion::nostalgic"),
                                                (f"lsn_{TAG}_jp", "emotion::hype")}
    used = q("MATCH (a:Ad)-[:USED_LESSON]->(l:Lesson) RETURN a.id AS a, l.lid AS l")
    assert {(x["a"], x["l"]) for x in used} == {(ads["b1"].id, f"lsn_{TAG}_uk"), (ads["b2"].id, f"lsn_{TAG}_gl")}
    rec = q("MATCH (r:Run)-[:RECALLED]->(l:Lesson) RETURN r.id AS r, l.lid AS l")
    assert {(x["r"], x["l"]) for x in rec} == {(r2.id, f"lsn_{TAG}_uk"), (r2.id, f"lsn_{TAG}_gl")}
    props = q(f"MATCH (l:Lesson) WHERE l.lid = 'lsn_{TAG}_gl' RETURN l.island AS i, l.wins AS w, l.total AS t, "
              "l.source AS s, l.idea AS idea")
    assert props == [{"i": "", "w": 0, "t": 1, "s": "synthetic", "idea": IDEA1}]


def test_prior_lessons_cross_idea(two_runs):
    bank, r1, r2, ads, _ = two_runs
    got = run_(bank.prior_lessons(["UK", "US"], IDEA2, exclude_run_id=r2.id))
    ids = [l.id for l in got]
    assert all(isinstance(l, Lesson) for l in got)
    assert f"lsn_{TAG}_r2" not in ids  # run 2's own lesson is excluded
    assert f"lsn_{TAG}_jp" not in ids  # Japan is not one of run 2's islands
    assert ids[0] == f"lsn_{TAG}_uk"  # strongest evidence (2/3, n=3) first
    assert f"lsn_{TAG}_gl" in ids
    assert f"lsn_{TAG}_uk2" not in ids  # near-duplicate text deduped
    uk = got[0]
    assert uk.run_id == r1.id and uk.idea == IDEA1 and uk.gene_key == "emotion" and uk.wins == 2 and uk.total == 3
    assert set(uk.evidence_ad_ids) == {ads["a1"].id, ads["a2"].id, ads["a3"].id}
    gl = next(l for l in got if l.id == f"lsn_{TAG}_gl")
    assert gl.island is None and gl.polarity == "fails" and gl.source == "synthetic"
    assert len(run_(bank.prior_lessons(["UK"], IDEA2, r2.id, limit=1))) == 1
    # run 1 sees run 2's lesson
    assert f"lsn_{TAG}_r2" in [l.id for l in run_(bank.prior_lessons(["UK"], IDEA1, r1.id))]


def test_cross_idea_stats_and_named_queries(two_runs):
    bank, *_ = two_runs
    st = run_(bank.cross_idea_stats("UK"))
    assert st and set(st) <= {"emotion", "format", "audience_lens"}
    emo = {x["value"]: x for x in st["emotion"]}
    # "Nostalgic"/"nostalgic" merged across both ideas: run1 a1,a2 won, a3 culled; run2 b1 survived
    assert (emo["nostalgic"]["wins"], emo["nostalgic"]["n"]) == (3, 4)
    assert emo["nostalgic"]["win_rate"] == pytest.approx(0.75)
    assert emo["urgent"]["win_rate"] == 0.0
    assert st["emotion"][0]["value"] == "nostalgic"
    assert "story" in {x["value"] for x in st["format"]}
    r = run_(bank.query("lessons_by_island"))
    assert "error" not in r and "Lesson" in r["cypher"] and len(r["rows"]) == 5 and r["backend"] == "turingdb"
    r = run_(bank.query("cross_idea_genes"))
    assert "error" not in r and r["rows"]
    row = next(x for x in r["rows"] if x["island"] == "UK" and x["key"] == "emotion" and x["value"] == "nostalgic")
    assert row["ideas"] == 2 and row["runs"] == 2


def test_graph_scopes(two_runs):
    bank, r1, r2, ads, _ = two_runs
    g = run_(bank.graph("all"))
    check_graph(g, "turingdb")
    c = g["counts"]
    assert c["Run"] == 2 and c["Idea"] == 2 and c["Lesson"] == 5 and c["Island"] >= 3 and c["Gene"] > 0
    assert c.get("Finding") == 1 and f"Ad:{ads['a1'].id}" in {n["id"] for n in g["nodes"]}
    assert (f"Run:{r1.id}", f"Lesson:lsn_{TAG}_uk") in edge_set(g, "LEARNED")
    assert (f"Lesson:lsn_{TAG}_uk", "Gene:emotion::nostalgic") in edge_set(g, "ABOUT_GENE")
    assert (f"Ad:{ads['b1'].id}", f"Lesson:lsn_{TAG}_uk") in edge_set(g, "USED_LESSON")
    assert (f"Ad:{ads['a1'].id}", f"Run:{r1.id}") in edge_set(g, "IN_RUN")
    lab = {n["id"]: n["label"] for n in g["nodes"]}
    assert lab["Gene:emotion::nostalgic"] == "emotion: Nostalgic" or lab["Gene:emotion::nostalgic"].startswith("emotion:")
    assert lab["Island:UK"] == "UK" and lab[f"Lesson:lsn_{TAG}_uk"].startswith("works: UK")
    gr = run_(bank.graph("run", run_id=r2.id))
    check_graph(gr, "turingdb")
    assert gr["counts"]["Run"] == 1 and gr["scope"] == "run"
    gids = {n["id"] for n in gr["nodes"]}
    assert f"Ad:{ads['b2'].id}" in gids and f"Ad:{ads['a1'].id}" not in gids  # dead ads shown in run scope
    assert f"Lesson:lsn_{TAG}_uk" in gids  # recalled lesson of the earlier run
    assert (f"Run:{r2.id}", f"Lesson:lsn_{TAG}_uk") in edge_set(gr, "RECALLED")
    gi = run_(bank.graph("idea", run_id=r1.id))
    check_graph(gi, "turingdb")
    assert gi["runs"] == [r1.id]
    small = run_(bank.graph("all", limit=20))
    check_graph(small, "turingdb")
    assert len(small["nodes"]) <= 20


# --------------------------------------------------------------------------- #
# Event path (backfill) on TuringDB vs the memory bank
# --------------------------------------------------------------------------- #


def test_event_ingest_parity_with_memory(data_dir, tmp_path):
    from backend.genebank.turing import TuringGeneBank

    r1, r2, ads = scenario()
    evs = events_for(r1) + events_for(r2)
    tdb = TuringGeneBank(data_dir, graph="l_" + uuid.uuid4().hex[:8])
    tdb.ingest_events(evs)
    mem = MemoryGeneBank(tmp_path / "genebank.json")
    for ev in evs:
        run_(mem.record_event(ev))
    for bank in (tdb, mem):
        got = [l.id for l in run_(bank.prior_lessons(["UK", "US"], IDEA2, exclude_run_id=r2.id))]
        assert got[0] == f"lsn_{TAG}_uk" and set(got) == {f"lsn_{TAG}_uk", f"lsn_{TAG}_gl"}, bank.name
    ts, ms = run_(tdb.cross_idea_stats("UK")), run_(mem.cross_idea_stats("UK"))
    assert ts == ms and ts["emotion"][0]["value"] == "nostalgic"
    tl = {(x["lesson"], x["wins"], x["total"]) for x in run_(tdb.query("lessons_by_island"))["rows"]}
    ml = {(x["lesson"], x["wins"], x["total"]) for x in run_(mem.query("lessons_by_island"))["rows"]}
    assert tl == ml and len(tl) == 5
    tg = {(x["island"], x["key"], x["value"], x["wins"], x["n"]) for x in run_(tdb.query("cross_idea_genes"))["rows"]}
    mg = {(x["island"], x["key"], x["value"], x["wins"], x["n"]) for x in run_(mem.query("cross_idea_genes"))["rows"]}
    assert tg == mg and tg
    for scope, rid in (("all", None), ("run", r2.id), ("run", r1.id)):
        t, m = run_(tdb.graph(scope, run_id=rid)), run_(mem.graph(scope, run_id=rid))
        check_graph(t, "turingdb")
        check_graph(m, "memory")
        assert {n["id"] for n in t["nodes"] if n["type"] in ("Run", "Idea", "Lesson", "Island", "Ad", "Finding")} == \
               {n["id"] for n in m["nodes"] if n["type"] in ("Run", "Idea", "Lesson", "Island", "Ad", "Finding")}, scope
        for et in ("LEARNED", "RECALLED", "USED_LESSON", "EVIDENCED_BY", "EXPLORES", "IN_RUN"):
            assert edge_set(t, et) == edge_set(m, et), (scope, et)


# --------------------------------------------------------------------------- #
# Memory bank API + resilient wrapper (no TuringDB needed)
# --------------------------------------------------------------------------- #


def test_memory_commit_lessons_and_persist(tmp_path):
    mem = MemoryGeneBank(tmp_path / "genebank.json")
    r1, r2, ads = scenario()
    for ev in events_for(r1)[:-1]:  # no lessons_learned event: commit_lessons alone must store them
        run_(mem.record_event(ev))
    cid = run_(mem.commit_lessons(r1, r1.lessons))
    assert cid.startswith("mem-lessons-")
    again = MemoryGeneBank(tmp_path / "genebank.json")
    got = run_(again.prior_lessons(["UK"], IDEA2, exclude_run_id=r2.id))
    assert [l.id for l in got][:1] == [f"lsn_{TAG}_uk"]
    assert run_(again.prior_lessons(["UK"], IDEA1, exclude_run_id=r1.id)) == []
    assert run_(again.cross_idea_stats("UK"))["emotion"][0]["value"] == "nostalgic"


def test_resilient_wrapper_falls_back_for_lessons(tmp_path):
    class Broken:
        name = "turingdb"

        async def record_event(self, ev):
            raise RuntimeError("engine down")

        async def commit_lessons(self, run, lessons):
            raise RuntimeError("engine down")

        async def prior_lessons(self, islands, idea, exclude_run_id=None, limit=12):
            raise RuntimeError("engine down")

        async def cross_idea_stats(self, island):
            raise RuntimeError("engine down")

        async def graph(self, scope="all", run_id=None, limit=400):
            raise RuntimeError("engine down")

    mem = MemoryGeneBank(tmp_path / "genebank.json")
    rb = ResilientGeneBank(Broken(), mem, max_failures=50)
    r1, r2, ads = scenario()
    for ev in events_for(r1):
        run_(rb.record_event(ev))
    assert run_(rb.commit_lessons(r1, r1.lessons)).startswith("mem-lessons-")
    assert [l.id for l in run_(rb.prior_lessons(["UK"], IDEA2, r2.id))][0] == f"lsn_{TAG}_uk"
    assert run_(rb.cross_idea_stats("UK"))
    g = run_(rb.graph("all"))
    check_graph(g, "memory")
    assert g["counts"]["Lesson"] == 4
    assert rb.last_error and "engine down" in rb.last_error
