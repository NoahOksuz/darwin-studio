"""Offline tests for backend/voice (ElevenLabs matcher + renderer). httpx is mocked; no network, no spend."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import httpx
import pytest

from backend.config import reload_settings
from backend.models import VideoScript, VoiceChoice, VoiceSpec
from backend.voice import elevenlabs as el
from backend.voice import match as m

FAKE_KEY = "sk_test_SUPERSECRET_1234567890"


def lib_voice(vid, name, gender, age, accent, lang="en", descriptive="", use_case="", description="", clones=100,
              owner="owner_" + "x" * 8, **kw):
    d = {"public_owner_id": owner, "voice_id": vid, "date_unix": 1, "name": name, "accent": accent,
         "gender": gender, "age": age, "descriptive": descriptive, "use_case": use_case, "category": "professional",
         "usage_character_count_1y": clones * 1000, "usage_character_count_7d": 1,
         "play_api_usage_character_count_1y": 1, "cloned_by_count": clones, "free_users_allowed": True,
         "live_moderation_enabled": False, "featured": False, "language": lang, "description": description,
         "preview_url": f"https://example.invalid/{vid}.mp3", "rate": 1}
    d.update(kw)
    return d


LIBRARY = [
    lib_voice("v_posh_f", "Arabella", "Female", "middle_aged", "british", descriptive="sophisticated",
              use_case="narrative_story", description="Classy, elegant British RP narrator.", clones=5000),
    lib_voice("v_brit_casual_f", "Kaz", "Female", "young", "british", descriptive="casual", use_case="social_media",
              clones=9000),
    lib_voice("v_us_f", "Jenny", "Female", "middle_aged", "american", descriptive="sophisticated",
              use_case="narrative_story", clones=20000),
    lib_voice("v_posh_m", "Rupert", "Male", "middle_aged", "british", descriptive="classy",
              use_case="advertisement", description="Refined, posh British gentleman.", clones=3000),
    lib_voice("v_hype_m", "Jake", "Male", "young", "american", descriptive="energetic", use_case="advertisement",
              description="Upbeat, excited hype voice.", clones=4000),
    lib_voice("v_chill_m", "Dude", "Male", "young", "american", descriptive="casual", use_case="conversational",
              clones=8000),
    lib_voice("v_ja_f", "Sakura", "Female", "young", "standard", lang="ja", descriptive="calm",
              use_case="narrative_story", description="Soft, soothing Japanese voice.", clones=700),
    lib_voice("v_ja_f2", "Yui", "Female", "young", "standard", lang="ja", descriptive="excited",
              use_case="characters_animation", clones=900),
]

ACCOUNT = [  # /v2/voices: premade voices, labels dict
    {"voice_id": "pre_george", "name": "George", "category": "premade",
     "labels": {"accent": "british", "gender": "male", "age": "middle_aged", "descriptive": "warm",
                "use_case": "narrative_story"}, "preview_url": None},
    {"voice_id": "pre_sarah", "name": "Sarah", "category": "premade",
     "labels": {"accent": "american", "gender": "female", "age": "young", "descriptive": "professional",
                "use_case": "informative_educational"}, "preview_url": None},
]


class FakeEleven:
    """httpx.MockTransport handler that emulates the four endpoints and records requests."""

    def __init__(self, *, tts_refuses_unadded=False, slots=(5, 10), fail_all=False):
        self.calls: list[httpx.Request] = []
        self.added: list[str] = []
        self.tts_refuses_unadded = tts_refuses_unadded
        self.slots = slots
        self.fail_all = fail_all

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        assert req.headers.get("xi-api-key") == FAKE_KEY
        if self.fail_all:
            return httpx.Response(503, json={"detail": "down"})
        p = req.url.path
        if p == "/v1/shared-voices":
            q = req.url.params
            out = []
            for v in LIBRARY:
                if q.get("gender") and v["gender"].lower() != q["gender"]:
                    continue
                if q.get("language") and v["language"] != q["language"]:
                    continue
                if q.get("age") and v["age"] != q["age"]:
                    continue
                if q.get("accent") and v["accent"] != q["accent"]:
                    continue
                out.append(v)
            return httpx.Response(200, json={"voices": out, "has_more": False, "total_count": len(out)})
        if p == "/v2/voices":
            acct = ACCOUNT + [{"voice_id": a, "name": a, "category": "professional", "labels": {}} for a in self.added]
            return httpx.Response(200, json={"voices": acct, "has_more": False, "total_count": len(acct)})
        if p == "/v1/user/subscription":
            return httpx.Response(200, json={"voice_slots_used": self.slots[0], "voice_limit": self.slots[1]})
        if p.startswith("/v1/voices/add/"):
            vid = p.rsplit("/", 1)[-1]
            self.added.append(vid)
            return httpx.Response(200, json={"voice_id": vid})
        if p.startswith("/v1/text-to-speech/"):
            vid = p.rsplit("/", 1)[-1]
            known = {a["voice_id"] for a in ACCOUNT} | set(self.added)
            if self.tts_refuses_unadded and vid not in known:
                return httpx.Response(400, json={"detail": {"status": "voice_not_found",
                                                            "message": "A voice with that id was not found"}})
            assert req.url.params.get("output_format") == "mp3_44100_128"
            return httpx.Response(200, content=b"ID3fakeaudio", headers={"content-type": "audio/mpeg"})
        return httpx.Response(404, json={"detail": "nope"})


async def _nosleep(_s):
    return None


def client_for(fake: FakeEleven) -> el.ElevenLabsClient:
    return el.ElevenLabsClient(FAKE_KEY, transport=httpx.MockTransport(fake), sleep=_nosleep)


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    for k in ("ELEVEN_KEY", "ELEVENLABS_API_KEY", "FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET"):
        monkeypatch.setenv(k, "")
    reload_settings()
    m._ACCOUNT_CACHE.update(ts=0.0, voices=None)
    yield
    reload_settings()


def run(coro):
    return asyncio.run(coro)


def script_with(spec: VoiceSpec, text="Fresh coffee, slow mornings. Your new ritual starts today.") -> VideoScript:
    return VideoScript(ad_id="ad_1", run_id="run_x", title="t", voiceover={"text": text, "language": spec.language},
                       voice_spec=spec)


# --------------------------------------------------------------------------- scoring
def test_posh_british_female_picks_sophisticated_british_voice():
    fake = FakeEleven()
    spec = VoiceSpec(gender="female", age="middle_aged", accent="british RP", language="en", delivery="posh")
    c = run(m.match_voice(spec, client=client_for(fake)))
    assert c.provider == "elevenlabs"
    assert c.voice_id == "v_posh_f", c
    assert c.gender == "female" and "british" in c.accent
    assert "sophisticated" in c.why or "classy" in c.why
    assert 1 <= len(c.candidates) <= 5
    assert c.candidates[0]["voice_id"] == "v_posh_f"
    assert all(cd["labels"]["gender"] == "female" for cd in c.candidates)


def test_posh_british_male_and_energetic_american_male():
    fake = FakeEleven()
    posh = run(m.match_voice(VoiceSpec(gender="male", age="middle_aged", accent="british", delivery="posh"),
                             client=client_for(fake)))
    assert posh.voice_id in ("v_posh_m", "pre_george")
    assert posh.voice_id == "v_posh_m"  # classy+advertisement beats warm premade by > 0.05
    hype = run(m.match_voice(VoiceSpec(gender="male", age="young", accent="american", delivery="energetic",
                                       pace="fast", energy=5), client=client_for(fake)))
    assert hype.voice_id == "v_hype_m"


def test_calm_japanese_female_requires_japanese_voice():
    fake = FakeEleven()
    c = run(m.match_voice(VoiceSpec(gender="female", age="young", accent="japanese", language="ja", delivery="calm"),
                          client=client_for(fake)))
    assert c.voice_id == "v_ja_f"
    assert c.language == "ja"
    assert all(cd["labels"]["language"] == "ja" for cd in c.candidates)  # English premades excluded


def test_score_components():
    spec = VoiceSpec(gender="female", age="young", accent="american", delivery="energetic")
    good = m._voice_from_library(lib_voice("a", "A", "female", "young", "american", descriptive="upbeat",
                                           use_case="advertisement", description="energetic and excited"))
    bad = m._voice_from_library(lib_voice("b", "B", "male", "old", "british", descriptive="calm"))
    assert m.score_voice(spec, good)[0] > m.score_voice(spec, bad)[0] + 0.4
    assert m.accent_key("British RP") == "british"
    assert m.accent_key("General American") == "american"


def test_voice_settings_mapping():
    calm = m.voice_settings_for(VoiceSpec(delivery="calm", pace="slow", energy=1))
    hype = m.voice_settings_for(VoiceSpec(delivery="energetic", pace="fast", energy=5))
    assert calm["stability"] > hype["stability"]
    assert hype["style"] > calm["style"]
    assert calm["speed"] < 1.0 < hype["speed"] <= 1.2


def test_library_queries_cached(tmp_path):
    fake = FakeEleven()
    spec = VoiceSpec(gender="female", accent="british", delivery="posh")
    run(m.match_voice(spec, client=client_for(fake)))
    n1 = sum(1 for r in fake.calls if r.url.path == "/v1/shared-voices")
    run(m.match_voice(spec, client=client_for(fake)))
    n2 = sum(1 for r in fake.calls if r.url.path == "/v1/shared-voices")
    assert n1 >= 2 and n2 == n1
    assert list((tmp_path / "runs" / "voice_cache").glob("*.json"))


def test_prefers_account_voice_when_close():
    fake = FakeEleven()
    # only American female voices: Jenny (library, sophisticated) vs Sarah (premade in account)
    spec = VoiceSpec(gender="female", age="young", accent="american", delivery="authoritative")
    c = run(m.match_voice(spec, client=client_for(fake)))
    if c.voice_id == "pre_sarah":
        assert "already in account" in c.why


# --------------------------------------------------------------------------- llm pick
class FakeLLM:
    is_mock = False

    def __init__(self, pick):
        self.pick = pick

    async def complete_json(self, task, system, user, schema, **kw):
        assert task == "voice_pick" and "options" in user
        return {"voice_id": self.pick, "reason": "younger feel suits Gen-Z"}


def test_llm_can_pick_among_top5():
    fake = FakeEleven()
    spec = VoiceSpec(gender="female", age="middle_aged", accent="british", delivery="posh")
    c = run(m.match_voice(spec, llm=FakeLLM("v_brit_casual_f"), client=client_for(fake)))
    assert c.voice_id == "v_brit_casual_f" and "Gen-Z" in c.why
    c2 = run(m.match_voice(spec, llm=FakeLLM("not_a_candidate"), client=client_for(fake)))
    assert c2.voice_id == "v_posh_f"


# --------------------------------------------------------------------------- render
def test_render_direct_tts(tmp_path):
    fake = FakeEleven()
    spec = VoiceSpec(gender="female", accent="british", delivery="posh")
    sc = script_with(spec)
    c = run(m.match_voice(spec, sc, client=client_for(fake)))
    out = tmp_path / "runs" / "run_x" / "assets" / f"{sc.id}_vo.mp3"
    a = run(m.render_voiceover(sc, c, out, client=client_for(fake)))
    assert out.read_bytes().startswith(b"ID3")
    assert a.kind == "audio" and a.model == "elevenlabs:eleven_multilingual_v2"
    assert a.url == f"/runs/run_x/assets/{sc.id}_vo.mp3"
    assert a.cost_usd == pytest.approx(len(sc.voiceover.text) / 1000 * 0.08, rel=1e-3)
    assert not fake.added
    body = json.loads(next(r for r in fake.calls if "text-to-speech" in r.url.path).content)
    assert "language_code" not in body  # multilingual_v2 rejects it
    assert set(body["voice_settings"]) >= {"stability", "similarity_boost", "style", "speed"}


def test_render_adds_library_voice_once_when_refused(tmp_path):
    fake = FakeEleven(tts_refuses_unadded=True)
    spec = VoiceSpec(gender="male", accent="british", delivery="posh")
    sc = script_with(spec)
    c = run(m.match_voice(spec, sc, client=client_for(fake)))
    assert c.voice_id == "v_posh_m"
    a = run(m.render_voiceover(sc, c, tmp_path / "a" / "vo.mp3", client=client_for(fake)))
    assert fake.added == ["v_posh_m"] and "added" in a.prompt


def test_render_slots_full_reuses_account_voice(tmp_path):
    fake = FakeEleven(tts_refuses_unadded=True, slots=(10, 10))
    spec = VoiceSpec(gender="male", accent="british", delivery="posh")
    sc = script_with(spec)
    c = run(m.match_voice(spec, sc, client=client_for(fake)))
    a = run(m.render_voiceover(sc, c, tmp_path / "vo.mp3", client=client_for(fake)))
    assert fake.added == []
    assert "pre_george" in a.prompt


# --------------------------------------------------------------------------- fallback chain
def test_no_key_no_fal_gives_none():
    c = run(m.match_voice(VoiceSpec()))
    assert c.provider == "none" and c.why


def test_api_error_falls_back_to_fal_presets(monkeypatch):
    monkeypatch.setenv("FAL_KEY", "fal_dummy")
    fake = FakeEleven(fail_all=True)
    c = run(m.match_voice(VoiceSpec(gender="male", accent="british", delivery="posh"), client=client_for(fake)))
    assert c.provider == "fal-elevenlabs"
    assert c.name in ("George", "Daniel")
    assert any(r.url.path == "/v1/shared-voices" for r in fake.calls)
    assert len([r for r in fake.calls if r.url.path == "/v1/shared-voices"]) >= 3  # retried 5xx


def test_no_key_with_fal_uses_presets(monkeypatch):
    monkeypatch.setenv("FAL_KEY", "fal_dummy")
    c = run(m.match_voice(VoiceSpec(gender="female", age="young", accent="american", delivery="energetic")))
    assert c.provider == "fal-elevenlabs" and c.name == "Laura"
    c2 = run(m.match_voice(VoiceSpec(gender="female", accent="british", delivery="posh")))
    assert c2.name in ("Alice", "Lily")


def test_render_none_raises(tmp_path):
    sc = script_with(VoiceSpec())
    with pytest.raises(m.VoiceUnavailable):
        run(m.render_voiceover(sc, VoiceChoice(provider="none"), tmp_path / "x.mp3"))


def test_render_eleven_failure_falls_back_to_fal(monkeypatch, tmp_path):
    monkeypatch.setenv("FAL_KEY", "fal_dummy")
    called = {}

    async def fake_fal(text, spec, voice, out):
        called["voice"] = voice
        out.write_bytes(b"ID3")
        from backend.models import Asset
        return Asset(kind="audio", url=str(out), model="fal:x")

    monkeypatch.setattr(m, "_render_fal", fake_fal)
    fake = FakeEleven(fail_all=True)
    spec = VoiceSpec(gender="male", accent="british", delivery="posh")
    sc = script_with(spec)
    choice = VoiceChoice(provider="elevenlabs", voice_id="v_posh_m", name="Rupert")
    a = run(m.render_voiceover(sc, choice, tmp_path / "vo.mp3", client=client_for(fake)))
    assert a.kind == "audio" and called["voice"] in ("George", "Daniel")


# --------------------------------------------------------------------------- secrets
def test_key_never_in_repr_logs_or_errors(caplog, monkeypatch):
    monkeypatch.setenv("ELEVEN_KEY", FAKE_KEY)
    reload_settings()
    caplog.set_level(logging.DEBUG)
    cl = el.ElevenLabsClient(transport=httpx.MockTransport(FakeEleven(fail_all=True)), sleep=_nosleep)
    assert FAKE_KEY not in repr(cl) and FAKE_KEY not in str(cl)
    with pytest.raises(el.ElevenLabsError) as ei:
        run(cl.shared_voices(gender="female"))
    assert FAKE_KEY not in str(ei.value)
    c = run(m.match_voice(VoiceSpec(), client=cl))
    assert FAKE_KEY not in c.model_dump_json()
    assert FAKE_KEY not in caplog.text
    from backend.config import get_settings
    assert get_settings().eleven_key_present is True
    assert FAKE_KEY not in json.dumps(get_settings().public_dict())


def test_alias_env_var(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", FAKE_KEY)
    assert el.eleven_available()
