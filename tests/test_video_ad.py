"""Winner 20 s video ad (backend/render/video_ad.py): offline — fake fal, MockLLM, tiny ffmpeg renders."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import time

import pytest

from backend.llm import MockLLM
from backend.models import Ad, Brief, Genome
from backend.render import fal_render, video_ad

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _ad(ad_id="ad_vid01", island="UK"):
    return Ad(
        id=ad_id, run_id="run_v", generation=2, island=island,
        genome=Genome(hook="Which edge changed?", angle="debugging through data history", emotion="detective satisfaction",
                      format="before/after", visual_motif="graph with one highlighted edge",
                      claim="Git-like history helps pinpoint which data change altered an output",
                      cta="Walk through the debugging guide", audience_lens="backend engineer"),
        headline="git blame, for your graph",
        script="An agent goes wrong. Compare graph versions, find the edge that changed and the commit behind it.",
        species_name="Culpa graphica",
    )


def _brief():
    return Brief(product="TuringDB", brand="TuringDB", brand_rules=["Never invent statistics"],
                 banned_claims=["fastest graph database", "10x faster"])


def test_mock_storyboard_shape():
    sb = asyncio.run(video_ad.make_storyboard(_ad(), _brief(), MockLLM()))
    assert len(sb["shots"]) == 3 and sb["llm"] == "mock"
    assert sb["shots"][2]["on_screen"] == "git blame, for your graph"  # approved headline verbatim
    for s in sb["shots"]:
        assert s["image_prompt"] and s["motion_prompt"] and len(s["on_screen"]) <= 46 or s is sb["shots"][2]
    assert 15 <= len(sb["voiceover"].split()) <= 55
    assert sb["voice"] in video_ad.VOICES


def test_sanitize_rejects_invented_numbers_and_banned_claims():
    raw = {
        "campaign_look": "cream and ink",
        "shots": [
            {"beat": "hook", "image_prompt": "a", "motion_prompt": "m", "on_screen": "3x fewer bugs"},
            {"beat": "proof", "image_prompt": "b", "motion_prompt": "m", "on_screen": "The fastest graph database"},
            {"beat": "payoff", "image_prompt": "c", "motion_prompt": "m", "on_screen": "anything"},
        ],
        "voiceover": "Teams fix bugs 87% faster with TuringDB. " * 3,
        "voice": "Sarah", "music_mood": "calm piano",
    }
    sb = video_ad.sanitize_storyboard(raw, _ad(), _brief())
    assert sb["shots"][0]["on_screen"] == "Which edge changed?"   # invented "3x" -> deterministic hook
    assert "fastest" not in sb["shots"][1]["on_screen"].lower()
    assert sb["shots"][2]["on_screen"] == "git blame, for your graph"
    assert "87" not in sb["voiceover"]                              # invented stat dropped
    assert sb["voice"] == "Sarah" and sb["music_mood"] == "calm piano" and sb["llm"] == "claude"


def test_estimate_under_two_dollars():
    est = video_ad.estimate_winner_ad_cost()
    assert 0.5 < est["fal_usd"] <= 2.0
    assert est["fal_usd"] == pytest.approx(sum(est["items"].values()))


# --------------------------------------------------------------------------- full pipeline, fake fal

def _make_media(dest, kind):
    if kind == "image":
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180", "-frames:v", "1", str(dest)]
    elif kind == "video":
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=24:d=1.5",
               "-pix_fmt", "yuv420p", str(dest)]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=330:d=3", str(dest)]
    subprocess.run(cmd, check=True, timeout=60)


class _FakeFal:
    def __init__(self):
        self.calls = []

    async def subscribe_async(self, model, arguments, headers=None, client_timeout=None, **kw):
        assert client_timeout
        self.calls.append((model, arguments))
        if "image-to-video" in model:
            return {"video": {"url": f"https://v3.fal.media/files/x/clip{len(self.calls)}.mp4"}}
        if "tts" in model:
            return {"audio": {"url": "https://v3.fal.media/files/x/vo.mp3"}}
        if "lyria" in model or "stable-audio" in model:
            return {"audio": {"url": "https://v3.fal.media/files/x/music.wav"}}
        return {"images": [{"url": f"https://v3.fal.media/files/x/img{len(self.calls)}.png", "content_type": "image/png"}]}

    async def upload_file_async(self, path):
        return "https://v3.fal.media/files/x/upload.png"


@pytest.fixture
def fake_fal(monkeypatch):
    fake = _FakeFal()
    monkeypatch.setitem(sys.modules, "fal_client", fake)
    monkeypatch.setenv("FAL_KEY", "test-not-a-real-key")
    monkeypatch.setenv("FAL_BUDGET_USD", "5")

    async def fake_download(url, dest):
        kind = "video" if url.endswith(".mp4") else "audio" if url.endswith((".mp3", ".wav")) else "image"
        await asyncio.to_thread(_make_media, dest, kind)
    monkeypatch.setattr(fal_render, "_download", fake_download)
    # tiny frames keep the ffmpeg part fast; the pipeline is the same
    monkeypatch.setattr(video_ad, "W", 320)
    monkeypatch.setattr(video_ad, "H", 180)
    return fake


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_render_winner_ad_end_to_end_and_cache(tmp_path, fake_fal):
    run_dir = tmp_path / "run_v"
    logs = []

    async def emit(t, d):
        logs.append((t, d))

    asset = asyncio.run(video_ad.render_winner_ad(_ad(), _brief(), run_dir, MockLLM(), emit=emit))
    out = run_dir / "assets" / "ad_vid01_ad20.mp4"
    assert out.exists() and (run_dir / "assets" / "ad_vid01_ad20.jpg").exists()
    assert asset.kind == "video" and asset.url == "/runs/run_v/assets/ad_vid01_ad20.mp4"
    assert asset.model.startswith("fal: ") and asset.model.endswith("+ ffmpeg")
    assert abs(video_ad.probe_duration(out) - 20.0) < 0.15
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,pix_fmt",
                              "-of", "json", str(out)], capture_output=True, text=True).stdout
    kinds = {s["codec_type"]: s for s in json.loads(streams)["streams"]}
    assert kinds["video"]["codec_name"] == "h264" and kinds["video"]["pix_fmt"] == "yuv420p"
    assert kinds["audio"]["codec_name"] == "aac"
    models = [m for m, _ in fake_fal.calls]
    assert models.count(video_ad.HERO_IMAGE_MODEL) == 1 and models.count(video_ad.EDIT_MODEL) == 2
    assert models.count(video_ad.i2v_model()) == 3
    assert video_ad.TTS_MODEL in models and video_ad.MUSIC_MODEL in models
    for m, args in fake_fal.calls:
        if "image-to-video" in m:
            assert args["duration"] == "6" and args["image_url"].startswith("https://")
    spent = json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"]
    assert spent == pytest.approx(asset.cost_usd, abs=1e-6)
    assert asset.cost_usd <= 2.0
    msgs = [d["message"] for t, d in logs if t == "log"]
    assert any("storyboard ready" in m for m in msgs) and any("shot 2/3 animated" in m for m in msgs)

    # same ad -> cached, no new fal call, no new spend
    n = len(fake_fal.calls)
    again = asyncio.run(video_ad.render_winner_ad(_ad(), _brief(), run_dir, MockLLM()))
    assert len(fake_fal.calls) == n and again.url == asset.url and again.cost_usd == pytest.approx(asset.cost_usd)
    assert json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"] == pytest.approx(spent)


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_failed_animation_falls_back_to_still(tmp_path, fake_fal):
    orig = fake_fal.subscribe_async

    async def flaky(model, arguments, headers=None, client_timeout=None, **kw):
        if "image-to-video" in model:
            raise RuntimeError("model down")
        return await orig(model, arguments, headers=headers, client_timeout=client_timeout)
    fake_fal.subscribe_async = flaky
    asset = asyncio.run(video_ad.render_winner_ad(_ad("ad_vid02"), _brief(), tmp_path / "run_v", MockLLM()))
    assert abs(video_ad.probe_duration(tmp_path / "run_v" / "assets" / "ad_vid02_ad20.mp4") - 20.0) < 0.15
    # video reservations refunded: only images + audio are billed
    spent = json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"]
    assert spent == pytest.approx(asset.cost_usd, abs=1e-6) and spent < 0.6


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_timed_out_job_is_recovered(tmp_path, fake_fal):
    """fal's client timeout includes queue time: the billed job is fetched by request id, not thrown away."""
    class FalClientTimeoutError(Exception):
        def __init__(self, request_id):
            super().__init__("timeout")
            self.request_id = request_id

    class Completed:
        error = None

    orig = fake_fal.subscribe_async
    recovered = []

    async def slow_tts(model, arguments, headers=None, client_timeout=None, **kw):
        if "tts" in model:
            kw["on_enqueue"]("req-tts-1")
            raise FalClientTimeoutError("req-tts-1")
        return await orig(model, arguments, headers=headers, client_timeout=client_timeout)

    async def status_async(model, rid):
        return Completed()

    async def result_async(model, rid):
        recovered.append(rid)
        return {"audio": {"url": "https://v3.fal.media/files/x/vo.mp3"}}
    fake_fal.subscribe_async = slow_tts
    fake_fal.status_async = status_async
    fake_fal.result_async = result_async
    asset = asyncio.run(video_ad.render_winner_ad(_ad("ad_vid05"), _brief(), tmp_path / "run_v", MockLLM()))
    assert recovered == ["req-tts-1"] and "elevenlabs" in asset.model


def test_budget_guard(tmp_path, fake_fal, monkeypatch):
    monkeypatch.setenv("FAL_BUDGET_USD", "0.5")
    with pytest.raises(fal_render.FalBudgetExceeded):
        asyncio.run(video_ad.render_winner_ad(_ad("ad_vid03"), _brief(), tmp_path / "run_v", MockLLM()))
    assert fake_fal.calls == []


def test_no_fal_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("FAL_KEY", "")
    with pytest.raises(RuntimeError):
        asyncio.run(video_ad.render_winner_ad(_ad("ad_vid04"), _brief(), tmp_path / "run_v", MockLLM()))


# --------------------------------------------------------------------------- API

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    for k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "MIROFISH_URL", "FIRECRAWL_API_KEY"):
        monkeypatch.setenv(k, "")
    from backend.config import reload_settings

    reload_settings()
    import backend.runner as runner_mod
    from backend.genebank.memory import MemoryGeneBank
    from fastapi.testclient import TestClient

    monkeypatch.setattr(runner_mod, "manager", runner_mod.RunManager(llm=MockLLM(), genebank=MemoryGeneBank()))
    from backend.app import app

    with TestClient(app) as c:
        yield c
    reload_settings()


def test_api_winner_video(client, tmp_path):
    import backend.runner as runner_mod

    r = client.post("/api/runs", json={"brief": {"population_per_island": 3, "generations": 1},
                                       "settings": {"auto_approve": True, "auto_approve_research": True}})
    rid = r.json()["run_id"]
    client.post(f"/api/runs/{rid}/start")
    t0 = time.time()
    while time.time() - t0 < 30:
        evo = runner_mod.manager.evos.get(rid)
        if evo is not None and evo.done:
            break
        time.sleep(0.05)
    # no winner yet -> 409
    assert client.post(f"/api/runs/{rid}/winner/video").status_code == 409
    wid = client.post(f"/api/runs/{rid}/finish").json()["winner_id"]
    assert wid
    assert not runner_mod.manager.winner_video_running(rid)  # no FAL_KEY: never auto-started
    st = client.get(f"/api/runs/{rid}/winner/video").json()
    assert st["ad_id"] == wid and st["cached"] is False and st["fal"] is False and st["estimated_usd"] <= 2.0
    # no fal -> 409 (nothing spent)
    assert client.post(f"/api/runs/{rid}/winner/video").status_code == 409
    # a cached video is recorded on the ad without spending
    assets = tmp_path / "runs" / rid / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / f"{wid}_ad20.mp4").write_bytes(b"fake mp4")
    r = client.post(f"/api/runs/{rid}/winner/video")
    assert r.status_code == 200 and r.json()["cached"] is True
    t0 = time.time()
    while time.time() - t0 < 5:
        ad = client.get(f"/api/runs/{rid}/state").json()["ads"][wid]
        if any(a["kind"] == "video" for a in ad["assets"]):
            break
        time.sleep(0.05)
    vids = [a for a in ad["assets"] if a["kind"] == "video"]
    assert vids and vids[0]["url"].endswith(f"{wid}_ad20.mp4") and vids[0]["cost_usd"] == 0


# --------------------------------------------------------------------------- video from the selected script (§13)

def _script(sid="scr_test0001"):
    from backend.models import Scene, VideoScript, VoiceSpec, Voiceover

    scenes = [
        Scene(idx=0, start_s=0, end_s=4, on_screen_text="判定が変わった。なぜ?", visual_prompt="whiteboard, red circle",
              motion_prompt="slow drift"),
        Scene(idx=1, start_s=4, end_s=9, on_screen_text="二つの時点を比べる", visual_prompt="lead at a laptop",
              motion_prompt="subtle UI transition"),
        Scene(idx=2, start_s=9, end_s=16.5, on_screen_text="Check the history", visual_prompt="hands, notebook",
              motion_prompt="rack focus"),  # 7.5 s > the 1.5 s fake clip: slowed + held
        Scene(idx=3, start_s=16.5, end_s=20, on_screen_text="まずは、履歴を読む", visual_prompt="two engineers",
              motion_prompt="gentle pull-back"),
    ]
    return VideoScript(id=sid, ad_id="ad_vid10", run_id="run_v", n=3, title="同じ現場の人間として", scenes=scenes,
                       voiceover=Voiceover(text="不正検知の判定が変わったとき、まず知りたいのは何が変わったのか。", language="ja"),
                       voice_spec=VoiceSpec(gender="male", language="ja", energy=3), music_mood="控えめなローファイ")


def _voice(vid="voiceKin00001"):
    from backend.models import VoiceChoice

    return VoiceChoice(script_id="scr_test0001", provider="elevenlabs", voice_id=vid,
                       name="Kin - Warm, Natural & Conversational", language="ja")


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_render_from_selected_script(tmp_path, fake_fal, monkeypatch):
    from backend.models import Asset
    from backend.render import script_ad

    run_dir = tmp_path / "run_v"
    (run_dir / "assets").mkdir(parents=True)
    # the script's ElevenLabs voice-over (fake: 21.5 s tone -> must be sped up / fitted into 20 s)
    vo = run_dir / "assets" / "scr_test0001_vo.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=220:d=21.5", str(vo)], check=True)
    vo_asset = Asset(kind="audio", url="/runs/run_v/assets/scr_test0001_vo.mp3", model="elevenlabs:eleven_multilingual_v2",
                     prompt="Kin (voiceKin00001): ...", cost_usd=0.013)
    import backend.voice as voice_mod

    async def no_tts(*a, **k):
        raise AssertionError("voice-over must be reused, not re-rendered")
    monkeypatch.setattr(voice_mod, "render_voiceover", no_tts)
    logs = []

    async def emit(t, d):
        logs.append((t, d))

    ad = _ad("ad_vid10", island="Japan")
    asset = asyncio.run(video_ad.render_winner_ad(ad, _brief(), run_dir, MockLLM(), emit=emit, script=_script(),
                                                  voice=_voice(), voiceover=vo_asset, selected_by="crowd+jev"))
    out = run_dir / "assets" / "ad_vid10_scr_test0001_ad20.mp4"
    assert out.exists() and (run_dir / "assets" / "ad_vid10_scr_test0001_ad20.jpg").exists()
    assert asset.url == "/runs/run_v/assets/ad_vid10_scr_test0001_ad20.mp4"
    assert "scr_test0001" in asset.model and "Kin" in asset.model
    assert abs(video_ad.probe_duration(out) - 20.0) < 0.15
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", str(out)],
                             capture_output=True, text=True).stdout
    assert {s["codec_type"] for s in json.loads(streams)["streams"]} == {"video", "audio"}
    models = [m for m, _ in fake_fal.calls]
    assert models.count(video_ad.HERO_IMAGE_MODEL) == 1 and models.count(video_ad.EDIT_MODEL) == 3  # 4 scenes
    assert models.count(video_ad.i2v_model()) == 4 and video_ad.TTS_MODEL not in models    # voice reused
    motions = [a["prompt"] for m, a in fake_fal.calls if "image-to-video" in m]
    assert any(p.startswith("rack focus") for p in motions)
    work = script_ad.script_work_dir(run_dir, "ad_vid10", "scr_test0001", "voiceKin00001")
    meta = json.loads((work / "result.json").read_text())
    assert meta["end_card"] == "overlay" and meta["voice_source"] == "elevenlabs" and 1.0 < meta["vo_tempo"] <= 1.15
    assert "voice: Kin" in meta["label"] and "crowd + Jev" in meta["label"]
    # Japanese on-screen text: a CJK font is used when one is installed
    if script_ad.cjk_fonts():
        assert "CJK" in script_ad.cjk_fonts()["serif"] or "apanese" in script_ad.cjk_fonts()["serif"]
        assert (work / "line_0_0.txt").read_text(encoding="utf-8") == "判定が変わった。なぜ?"
    assert (work / "end_subtitle.txt").read_text(encoding="utf-8") == "同じ現場の人間として"
    assert any(d.get("winner_video", {}).get("script_id") == "scr_test0001" for t, d in logs if t == "log")

    # same script + voice -> cache; another voice -> a new render
    n = len(fake_fal.calls)
    again = asyncio.run(video_ad.render_winner_ad(ad, _brief(), run_dir, script=_script(), voice=_voice(),
                                                  voiceover=vo_asset))
    assert len(fake_fal.calls) == n and again.url == asset.url
    assert script_ad.cached_script_asset(ad, run_dir, _script(), _voice("otherVoice123")) is None
    # the storyboard video of the same ad is a separate cache
    assert video_ad.cached_asset(ad, run_dir) is None


def test_script_scenes_normalised_and_estimate():
    from backend.render import script_ad

    sc = script_ad.normalize_scenes(_script())
    assert [(s["start"], s["end"]) for s in sc] == [(0, 4), (4, 9), (9, 16.5), (16.5, 20)]
    est = script_ad.estimate_script_ad_cost(4)
    assert est["fal_usd"] == pytest.approx(video_ad.PRICE_HERO + 3 * video_ad.PRICE_IMAGE + 4 * video_ad.I2V_PRICES[video_ad.i2v_model()]
                                           + video_ad.MUSIC_PRICES[video_ad.music_model()], abs=1e-3)


def test_api_winner_video_uses_selected_script(client, tmp_path):
    """POST /winner/video defaults to the selected script; a cached script video costs nothing and its
    asset_rendered event carries script_id; use_script=false keeps the storyboard path."""
    import backend.runner as runner_mod

    r = client.post("/api/runs", json={"brief": {"population_per_island": 3, "generations": 1},
                                       "settings": {"auto_approve": True, "auto_approve_research": True}})
    rid = r.json()["run_id"]
    client.post(f"/api/runs/{rid}/start")
    t0 = time.time()
    while time.time() - t0 < 30:
        evo = runner_mod.manager.evos.get(rid)
        if evo is not None and evo.done:
            break
        time.sleep(0.05)
    wid = client.post(f"/api/runs/{rid}/finish").json()["winner_id"]
    m = runner_mod.manager
    sc = _script("scr_api00001").model_copy(update={"ad_id": wid, "run_id": rid})

    async def seed():
        await m._emit(rid, "scripts_generated", {"ad_id": wid, "scripts": [sc.model_dump(mode="json")]})
        await m._emit(rid, "script_selected", {"ad_id": wid, "script_id": sc.id, "by": "crowd+jev", "reason": ""})
        await m._emit(rid, "voice_matched", {"ad_id": wid, "script_id": sc.id,
                                             "choice": _voice().model_copy(update={"script_id": sc.id}).model_dump()})
    client.portal.call(seed)
    st = client.get(f"/api/runs/{rid}/winner/video").json()
    assert st["script_id"] == sc.id and st["voice_name"] == "Kin" and st["cached"] is False
    assert client.get(f"/api/runs/{rid}/winner/video?use_script=false").json()["script_id"] is None
    # a cached script video (result.json keyed on script + voice) -> no spend, recorded with script_id
    from backend.render import script_ad

    run_dir = tmp_path / "runs" / rid
    (run_dir / "assets").mkdir(parents=True, exist_ok=True)
    script_ad.script_ad_path(run_dir, wid, sc.id).write_bytes(b"fake mp4")
    work = script_ad.script_work_dir(run_dir, wid, sc.id, "voiceKin00001")
    work.mkdir(parents=True)
    (work / "result.json").write_text(json.dumps({"model": f"fal: x + ffmpeg · script {sc.id}", "cost_usd": 1.2}))
    r = client.post(f"/api/runs/{rid}/winner/video", json={})
    assert r.status_code == 200 and r.json()["cached"] is True and r.json()["script_id"] == sc.id
    t0 = time.time()
    while time.time() - t0 < 5 and not any(e.type == "asset_rendered" and e.data.get("script_id") == sc.id
                                           for e in m.logs[rid].events):
        time.sleep(0.05)
    ev = [e for e in m.logs[rid].events if e.type == "asset_rendered" and e.data.get("script_id") == sc.id]
    assert ev and ev[0].data["asset"]["url"].endswith(f"{wid}_{sc.id}_ad20.mp4")
