"""Winner video scripts + voice (backend/scripts_gen.py, CONTRACT §13): offline — MockLLM, stubbed voice adapter."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from backend import scripts_gen
from backend.eventlog import EventLog
from backend.llm import MockLLM
from backend.models import (Ad, Asset, Brief, Genome, IslandProfile, Run, Twin, VideoScript, VoiceChoice, VoiceSpec)
from backend.state import apply_event, replay

RUN_ID = "run_scr_test"


def _brief() -> Brief:
    return Brief(idea="TuringDB: graph database with git-like versioning", product="TuringDB", brand="TuringDB",
                 brand_rules=["Never invent customer logos, testimonials or statistics"],
                 banned_claims=["fastest graph database", "10x faster than Neo4j"], islands=["Japan", "UK"])


def _ad(ad_id: str, island: str = "Japan") -> Ad:
    return Ad(id=ad_id, run_id=RUN_ID, generation=2, island=island,
              genome=Genome(hook="Which edge changed?", angle="debugging through data history",
                            emotion="detective satisfaction", format="before/after", visual_motif="graph with one edge",
                            claim="Git-like history helps pinpoint which data change altered an agent's output",
                            cta="Walk through the debugging guide", audience_lens="Backend engineer debugging agents"),
              headline="git blame, for your graph",
              script="An agent starts recommending the wrong supplier. Compare graph versions, find the edge that "
                     "changed and the commit behind it.", species_name="Culpa graphica",
              fitness={"local_crowd": 0.8, "jev": 0.7, "ensemble": 0.75})


def _events(base: Path, winner: str = "ad_win00001") -> EventLog:
    elog = EventLog(RUN_ID, base_dir=base, load_existing=False)
    run = Run(id=RUN_ID, brief=_brief())
    d = run.model_dump(mode="json")
    d.pop("ads")
    elog.append_nowait("run_started", {"run": d})
    elog.append_nowait("research_started", {"idea": run.brief.idea, "provider": "synthetic"})
    prof = IslandProfile(island="Japan", audience_notes="Technical buyers in a year-end sprint.",
                         persona_hints=["Backend engineer at a Tokyo enterprise", "Data platform lead at a fintech",
                                        "AI engineer at a startup", "Engineering manager planning budgets"])
    elog.append_nowait("research_profile", {"profile": prof.model_dump(mode="json")})
    twins = [Twin(id=f"twin_{i:04d}", island="Japan", name=f"Twin{i}", age_band="25-34", occupation="engineer",
                  segment=prof.persona_hints[i % 4], interests=["debugging", "calm explainers"]) for i in range(12)]
    elog.append_nowait("crowd_assembled", {"island": "Japan", "twins": [t.model_dump(mode="json") for t in twins],
                                           "reused": 0, "new": 12})
    for aid in (winner, "ad_other002"):
        elog.append_nowait("ad_born", {"ad": _ad(aid).model_dump(mode="json")})
    elog.append_nowait("predator_verdict", {"ad_id": "ad_other002", "predator": "predator_truth", "verdict": "kill",
                                            "reason": "Invented benchmark number."})
    elog.append_nowait("run_finished", {"winner_id": winner, "stats": {}})
    return elog


class FakeVoice:
    def __init__(self) -> None:
        self.matched: list[str] = []
        self.rendered: list[str] = []

    async def match_voice(self, spec: VoiceSpec, script: VideoScript | None = None, llm=None) -> VoiceChoice:
        self.matched.append(script.id if script else "")
        return VoiceChoice(provider="elevenlabs", voice_id=f"v_{spec.gender}_{spec.delivery}", name="Test Voice",
                           gender=spec.gender, language=spec.language, match_score=0.9, why="fits")

    async def render_voiceover(self, script: VideoScript, choice: VoiceChoice, out_path: Path) -> Asset:
        self.rendered.append(script.id)
        out_path.write_bytes(b"ID3fake")
        return Asset(kind="audio", url=f"/runs/{RUN_ID}/assets/{out_path.name}", model="elevenlabs:test", cost_usd=0.01)


def _setup(tmp_path: Path):
    elog = _events(tmp_path)
    run = replay(elog.events, RUN_ID)
    elog.state_hooks.append(lambda ev: apply_event(run, ev))

    async def emit(t: str, data: dict):
        return await elog.append(t, data)

    return elog, run, emit


def test_normalize_scenes_cover_20s_without_gaps():
    raw = [{"start_s": 0, "end_s": 7}, {"start_s": 9, "end_s": 12}, {"start_s": 12, "end_s": 30},
           {"start_s": 1, "end_s": 1}, {"start_s": 13, "end_s": 14}, {"start_s": 14, "end_s": 15},
           {"start_s": 15, "end_s": 16}]
    sc = scripts_gen.normalize_scenes(raw)
    assert 3 <= len(sc) <= 6
    assert sc[0].start_s == 0 and sc[-1].end_s == 20
    for a, b in zip(sc, sc[1:]):
        assert a.end_s == b.start_s and a.end_s > a.start_s
    two = scripts_gen.normalize_scenes([{"start_s": 0, "end_s": 10, "on_screen_text": "one two three four five six seven eight nine ten"},
                                        {"start_s": 10, "end_s": 20}])
    assert len(two) == 3 and two[-1].end_s == 20 and len(two[0].on_screen_text.split()) <= 8


def test_sanitize_drops_banned_and_invented_numbers():
    ad, brief = _ad("ad_x"), _brief()
    txt = "TuringDB is the fastest graph database. Teams debug 87% faster. Find the edge that changed."
    assert scripts_gen.sanitize_text(txt, ad, brief) == "Find the edge that changed."


def test_pipeline_generates_scores_selects_and_voices(tmp_path, monkeypatch):
    fake = FakeVoice()
    monkeypatch.setattr(scripts_gen, "_voice_api", lambda: (fake.match_voice, fake.render_voiceover))
    elog, run, emit = _setup(tmp_path)
    res = asyncio.run(scripts_gen.run_pipeline(run, MockLLM(), emit, tmp_path / RUN_ID, events=list(elog.events)))
    assert res["ad_id"] == "ad_win00001"
    scripts = res["scripts"]
    assert len(scripts) == 10 and len({s.id for s in scripts}) == 10
    assert [s.n for s in scripts] == list(range(1, 11))
    for s in scripts:
        assert 3 <= len(s.scenes) <= 6
        assert s.scenes[0].start_s == 0 and s.scenes[-1].end_s == 20 and s.duration_s == 20
        for a, b in zip(s.scenes, s.scenes[1:]):
            assert a.end_s == b.start_s
        assert s.voiceover.text and s.voice_spec.language == s.voiceover.language
    # deliberate spread: different lenses, segments, voices and languages
    assert len({s.title for s in scripts}) == 10
    assert len({s.target for s in scripts}) >= 4
    assert len({s.voice_spec.delivery for s in scripts}) >= 6
    assert {s.voiceover.language for s in scripts} == {"ja", "en"}
    # scores: one per script, crowd from the 12 twins + Jev, ensemble with the run weight
    entry = run.scripts["ad_win00001"]
    assert len(entry.scores) == 10
    w = run.settings.jev_weight
    for sc in entry.scores.values():
        assert sc.n_twins == 12 and sc.jev_ok and 0 <= sc.fitness <= 1
        assert sc.fitness == pytest.approx((1 - w) * sc.crowd + w * sc.jev, abs=1e-3)
        assert len(sc.top_quotes) <= 3 and sc.simulated
    assert sum(sc.stops for sc in entry.scores.values()) == 12
    best = max(entry.scores.values(), key=lambda s: s.fitness)
    assert entry.selected == best.script_id == res["selected"] and entry.selected_by == "crowd+jev"
    # exactly one voice match + ONE voice-over, for the selected script only
    assert fake.matched == [best.script_id] and fake.rendered == [best.script_id]
    assert entry.voice[best.script_id].provider == "elevenlabs"
    vo = entry.voiceovers[best.script_id]
    assert vo.kind == "audio" and vo.url.endswith(f"{best.script_id}_vo.mp3")
    assert (tmp_path / RUN_ID / "assets" / f"{best.script_id}_vo.mp3").exists()
    types = [e.type for e in elog.events]
    assert types.count("script_scored") == 10 and types.count("voiceover_rendered") == 1
    assert types.count("scripts_generated") == 1 and "cost_update" in types
    prog = [e.data["scripts"] for e in elog.events if e.type == "log" and "scripts" in e.data]
    assert all(e.data["message"].startswith("Scripts") for e in elog.events if e.type == "log" and "scripts" in e.data)
    assert {p["step"] for p in prog} <= {"writing", "scoring", "voice", "done", "failed"}
    assert {"step": "scoring", "done": 4, "total": 10} == {k: prog[[p.get("done") for p in prog].index(4)][k]
                                                           for k in ("step", "done", "total")}
    assert prog[-1]["step"] == "done"

    # human override -> selected_by human, re-match + render for that script only
    other = next(s for s in scripts if s.id != best.script_id)
    asyncio.run(scripts_gen.human_select(run, MockLLM(), emit, tmp_path / RUN_ID, ad_id="ad_win00001",
                                         script_id=other.id, reason="warmer voice"))
    entry = run.scripts["ad_win00001"]
    assert entry.selected == other.id and entry.selected_by == "human" and entry.selected_reason == "warmer voice"
    assert fake.rendered == [best.script_id, other.id] and other.id in entry.voiceovers
    # re-selecting the same script does not render (spend) again
    asyncio.run(scripts_gen.human_select(run, MockLLM(), emit, tmp_path / RUN_ID, ad_id="ad_win00001",
                                         script_id=other.id, reason="again"))
    assert fake.rendered == [best.script_id, other.id]

    # the reducer rebuilds the same state from the log
    again = replay(EventLog.load(RUN_ID, base_dir=tmp_path), RUN_ID)
    e2 = again.scripts["ad_win00001"]
    assert [s.id for s in e2.scripts] == [s.id for s in entry.scripts]
    assert e2.selected == other.id and e2.selected_by == "human"
    assert set(e2.scores) == set(entry.scores) and set(e2.voiceovers) == {best.script_id, other.id}


def test_mock_is_deterministic(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts_gen, "_voice_api", lambda: None)
    outs = []
    for k in range(2):
        d = tmp_path / f"r{k}"
        elog, run, emit = _setup(d)
        res = asyncio.run(scripts_gen.run_pipeline(run, MockLLM(), emit, d / RUN_ID, events=list(elog.events)))
        outs.append(([s.model_dump() for s in res["scripts"]], res["selected"]))
    assert outs[0] == outs[1]


def test_voice_adapter_missing_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts_gen, "_voice_api", lambda: None)
    elog, run, emit = _setup(tmp_path)
    res = asyncio.run(scripts_gen.run_pipeline(run, MockLLM(), emit, tmp_path / RUN_ID, events=list(elog.events)))
    entry = run.scripts["ad_win00001"]
    ch = entry.voice[res["selected"]]
    assert ch.provider == "none" and ch.why == "voice adapter unavailable"
    assert not entry.voiceovers and res["voiceover"] is None


def test_voice_adapter_raising_never_breaks(tmp_path, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("no credits")

    monkeypatch.setattr(scripts_gen, "_voice_api", lambda: (boom, boom))
    elog, run, emit = _setup(tmp_path)
    res = asyncio.run(scripts_gen.run_pipeline(run, MockLLM(), emit, tmp_path / RUN_ID, events=list(elog.events)))
    ch = run.scripts["ad_win00001"].voice[res["selected"]]
    assert ch.provider == "none" and "no credits" in ch.why


def test_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import runner as runner_mod
    from backend.app import app
    from backend.config import reload_settings
    from backend.genebank import MemoryGeneBank

    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    reload_settings()
    monkeypatch.setattr(scripts_gen, "_voice_api", lambda: None)
    _events(tmp_path).close()
    monkeypatch.setattr(runner_mod, "manager", runner_mod.RunManager(llm=MockLLM(), genebank=MemoryGeneBank()))
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/runs/{RUN_ID}/winner/scripts", json={})
            assert r.status_code == 200 and r.json()["ad_id"] == "ad_win00001"

            def state():
                return c.get(f"/api/runs/{RUN_ID}/state").json()

            t0 = time.time()
            while not (state().get("scripts", {}).get("ad_win00001", {}).get("voice")) and time.time() - t0 < 20:
                time.sleep(0.05)
            st = state()["scripts"]["ad_win00001"]
            assert len(st["scripts"]) == 10 and len(st["scores"]) == 10 and st["selected_by"] == "crowd+jev"
            # cached: no second generation without force
            assert c.post(f"/api/runs/{RUN_ID}/winner/scripts", json={}).json()["cached"] is True
            pick = next(s["id"] for s in st["scripts"] if s["id"] != st["selected"])
            r = c.post(f"/api/runs/{RUN_ID}/winner/scripts/select",
                       json={"ad_id": "ad_win00001", "script_id": pick, "reason": "human taste"})
            assert r.status_code == 200
            t0 = time.time()
            while state()["scripts"]["ad_win00001"]["selected"] != pick and time.time() - t0 < 10:
                time.sleep(0.05)
            assert state()["scripts"]["ad_win00001"]["selected_by"] == "human"
            assert c.post(f"/api/runs/{RUN_ID}/winner/scripts/select",
                          json={"ad_id": "ad_win00001", "script_id": "scr_nope"}).status_code == 404
    finally:
        monkeypatch.undo()
        reload_settings()


def test_pipeline_failure_emits_failed_step(tmp_path, monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("LLM down")

    monkeypatch.setattr(scripts_gen, "generate_scripts", broken)
    elog, run, emit = _setup(tmp_path)
    with pytest.raises(scripts_gen.ScriptsPipelineError):
        asyncio.run(scripts_gen.run_pipeline(run, MockLLM(), emit, tmp_path / RUN_ID, events=list(elog.events)))
    last = [e for e in elog.events if e.type == "log"][-1]
    assert last.data["scripts"]["step"] == "failed" and last.data["message"].startswith("Scripts")
