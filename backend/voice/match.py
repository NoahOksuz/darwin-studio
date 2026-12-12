"""Voice matcher + voice-over renderer (CONTRACT §13, Agent B).

    match_voice(spec, script=None, llm=None) -> VoiceChoice
    render_voiceover(script, choice, out_path) -> Asset(kind="audio")

Matching: ElevenLabs voice library (GET /v1/shared-voices) queried with hard filters (gender, language, age,
accent for English) + the account's own voices (GET /v2/voices), every candidate scored on gender / age /
language / accent / delivery keywords (descriptive, use_case, description) / popularity / quality.
A fast-tier LLM may pick among the top 5. Library queries are cached per spec in runs/voice_cache/.

Fallback chain: ElevenLabs (ELEVEN_KEY) -> fal-hosted ElevenLabs TTS (FAL_KEY, preset voices) -> provider "none".
Slots: an account voice that scores within 0.05 of the best library voice is preferred; rendering tries TTS
with the chosen id first and adds the library voice to the account (one slot) only if TTS refuses it, at
most one add per render, and never when voice_slots_used >= voice_limit.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from backend.config import get_settings, secret
from backend.models import Asset, VideoScript, VoiceChoice, VoiceSpec
from backend.voice import elevenlabs as el

log = logging.getLogger("darwin.voice")

CACHE_TTL_S = 24 * 3600
ACCOUNT_TTL_S = 300
FAL_TTS_ENDPOINT = "fal-ai/elevenlabs/tts/multilingual-v2"
FAL_PRICE_PER_1K = 0.10  # fal.ai model page, 2026-12-12

# --------------------------------------------------------------------------- vocab
DELIVERY_KEYWORDS: dict[str, list[str]] = {
    "posh": ["sophisticated", "classy", "elegant", "refined", "posh", "upper", "luxur", "polished", "crisp",
             "formal", "received pronunciation", " rp", "aristocrat", "velvet", "cultured", "proper"],
    "energetic": ["energetic", "upbeat", "excited", "hyped", "dynamic", "lively", "enthusias", "punchy", "bold",
                  "vibrant", "intense", "loud"],
    "happy": ["cheerful", "happy", "bright", "upbeat", "joyful", "positive", "smil", "sunny", "friendly", "bubbly"],
    "warm": ["warm", "friendly", "pleasant", "soothing", "gentle", "comforting", "kind", "inviting", "caring"],
    "calm": ["calm", "soothing", "relaxed", "soft", "gentle", "peaceful", "meditat", "serene", "tranquil", "mellow"],
    "narrator": ["narrat", "documentary", "storytell", "audiobook", "deep", "rich", "resonant", "story"],
    "conversational": ["conversational", "casual", "natural", "relatable", "chill", "everyday", "authentic"],
    "authoritative": ["authoritative", "confident", "professional", "commanding", "news", "trustworthy",
                      "serious", "deep", "strong", "assertive"],
    "playful": ["playful", "quirky", "fun", "cheeky", "whimsical", "sassy", "animated", "silly", "goofy"],
}
DELIVERY_USE_CASES: dict[str, list[str]] = {
    "posh": ["narrative_story", "advertisement", "informative_educational"],
    "energetic": ["advertisement", "social_media", "entertainment_tv"],
    "happy": ["advertisement", "social_media", "conversational"],
    "warm": ["narrative_story", "conversational", "advertisement"],
    "calm": ["narrative_story", "informative_educational", "conversational"],
    "narrator": ["narrative_story", "informative_educational", "narration", "audiobook", "documentary"],
    "conversational": ["conversational", "social_media"],
    "authoritative": ["informative_educational", "news", "advertisement"],
    "playful": ["characters_animation", "social_media", "entertainment_tv"],
}
# library search term per delivery (one extra query, finds e.g. "posh" voices not tagged by descriptive)
DELIVERY_SEARCH = {"posh": "posh", "energetic": "energetic", "happy": "cheerful", "warm": "warm", "calm": "calm",
                   "narrator": "narrator", "conversational": "conversational", "authoritative": "authoritative",
                   "playful": "playful"}
ACCENT_ALIASES: dict[str, set[str]] = {
    "british": {"british", "english", "uk", "rp", "received pronunciation", "london", "standard british",
                "southern english", "posh"},
    "american": {"american", "us", "usa", "general american", "standard american", "standard"},
    "australian": {"australian", "aussie"},
    "irish": {"irish"}, "scottish": {"scottish"}, "canadian": {"canadian"}, "indian": {"indian"},
    "japanese": {"japanese", "standard", "tokyo", "kanto", "standard japanese"},
    "french": {"french", "parisian", "standard"}, "german": {"german", "standard"},
    "spanish": {"spanish", "peninsular", "castilian", "standard"},
}
AGE_ORDER = ["young", "middle_aged", "old"]

# --------------------------------------------------------------------------- normalization


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def _norm_age(s: Any) -> str:
    a = _norm(s).replace("-", "_").replace(" ", "_")
    return {"middle": "middle_aged", "middleaged": "middle_aged", "adult": "middle_aged", "senior": "old",
            "elderly": "old", "youth": "young"}.get(a, a)


def accent_key(accent: str) -> str:
    a = _norm(accent)
    for k, aliases in ACCENT_ALIASES.items():
        if a == k or a in aliases or any(tok in aliases or tok == k for tok in re.split(r"[\s,/-]+", a)):
            if k == "american" and a == "standard":
                continue
            return k
    return a.split(" ")[0] if a else ""


def _voice_from_library(v: dict) -> dict:
    langs = {(_norm(v.get("language")))} | {_norm(x.get("language")) for x in (v.get("verified_languages") or [])
                                              if isinstance(x, dict)}
    return {
        "voice_id": v.get("voice_id", ""), "name": v.get("name", ""), "public_owner_id": v.get("public_owner_id"),
        "gender": _norm(v.get("gender")), "age": _norm_age(v.get("age")), "accent": _norm(v.get("accent")),
        "language": _norm(v.get("language")), "languages": sorted(x for x in langs if x),
        "descriptive": _norm(v.get("descriptive")), "use_case": _norm(v.get("use_case")).replace(" ", "_"),
        "description": (v.get("description") or "")[:300], "category": _norm(v.get("category")),
        "preview_url": v.get("preview_url"), "cloned_by_count": int(v.get("cloned_by_count") or 0),
        "usage_1y": int(v.get("usage_character_count_1y") or 0), "featured": bool(v.get("featured")),
        "rate": float(v.get("rate") or 1.0), "in_account": bool(v.get("is_added_by_user")),
    }


def _voice_from_account(v: dict) -> dict:
    lab = dict(v.get("labels") or {})
    langs = {_norm(lab.get("language"))} | {_norm(x.get("language")) for x in (v.get("verified_languages") or [])
                                             if isinstance(x, dict)}
    cat = _norm(v.get("category"))
    if cat == "premade" and not any(langs - {""}):
        langs.add("en")
    sharing = v.get("sharing") or {}
    return {
        "voice_id": v.get("voice_id", ""), "name": v.get("name", ""),
        "public_owner_id": sharing.get("public_owner_id") if isinstance(sharing, dict) else None,
        "gender": _norm(lab.get("gender")), "age": _norm_age(lab.get("age")), "accent": _norm(lab.get("accent")),
        "language": _norm(lab.get("language")) or ("en" if "en" in langs else ""), "languages": sorted(x for x in langs if x),
        "descriptive": _norm(lab.get("descriptive") or lab.get("description")),
        "use_case": _norm(lab.get("use_case") or lab.get("use case")).replace(" ", "_"),
        "description": (v.get("description") or "")[:300], "category": cat, "preview_url": v.get("preview_url"),
        "cloned_by_count": 0, "usage_1y": 0, "featured": False, "rate": 1.0, "in_account": True,
    }


# --------------------------------------------------------------------------- scoring
W = {"gender": 0.20, "age": 0.12, "language": 0.15, "accent": 0.18, "delivery": 0.25, "popularity": 0.06,
     "quality": 0.04}


def score_voice(spec: VoiceSpec, v: dict) -> tuple[float, list[str]]:
    """0..1 match score + human-readable reasons."""
    why: list[str] = []
    s = 0.0
    g = v.get("gender", "")
    if spec.gender == "neutral":
        s += W["gender"] * (1.0 if g in ("neutral", "non-binary", "") else 0.5)
    elif g == spec.gender:
        s += W["gender"]
        why.append(g)
    # age
    va = v.get("age", "")
    if va == spec.age:
        s += W["age"]
        why.append(va.replace("_", "-"))
    elif va in AGE_ORDER and abs(AGE_ORDER.index(va) - AGE_ORDER.index(spec.age)) == 1:
        s += W["age"] * 0.4
    # language
    lang = _norm(spec.language)
    if lang and (v.get("language") == lang or lang in (v.get("languages") or [])):
        s += W["language"]
    # accent
    want = accent_key(spec.accent)
    va_acc = v.get("accent", "")
    got = accent_key(va_acc)
    if want and (got == want or va_acc in ACCENT_ALIASES.get(want, set())):
        acc = 1.0
        if want == "british" and spec.delivery == "posh" and any(
                t in (v.get("description", "") + " " + va_acc).lower() for t in ("rp", "received", "posh", "standard")):
            acc = 1.0
        s += W["accent"] * acc
        why.append(f"{va_acc or want} accent")
    elif want and lang != "en" and va_acc in ("standard", ""):
        s += W["accent"] * 0.7
    elif not want:
        s += W["accent"] * 0.5
    # delivery: keywords in descriptive/use_case/description/name + use-case fit
    text = " " + " ".join([v.get("descriptive", ""), v.get("use_case", "").replace("_", " "),
                           v.get("description", ""), v.get("name", "")]).lower()
    kws = DELIVERY_KEYWORDS.get(spec.delivery, [])
    hits = sorted({k.strip() for k in kws if k in text})
    uc_hit = v.get("use_case", "") in DELIVERY_USE_CASES.get(spec.delivery, [])
    desc = v.get("descriptive", "")
    desc_hit = bool(desc) and any(k.strip() in desc for k in kws)  # the voice's own primary tag fits the delivery
    d = (0.4 if desc_hit else 0.0) + min(1.0, len(hits) / 3.0) * 0.4 + (0.2 if uc_hit else 0.0)
    if spec.delivery == "posh" and want == "british" and got == "british":
        d = min(1.0, d + 0.15)
    s += W["delivery"] * d
    if hits:
        why.append(f"{spec.delivery}: " + ", ".join(hits[:3]))
    if uc_hit:
        why.append(f"use case {v.get('use_case')}")
    # popularity (log-scaled clones + usage)
    pop = min(1.0, math.log10(1 + v.get("cloned_by_count", 0)) / 4.0 * 0.7
              + math.log10(1 + v.get("usage_1y", 0)) / 8.0 * 0.3)
    s += W["popularity"] * pop
    if v.get("cloned_by_count", 0) >= 1000:
        why.append(f"{v['cloned_by_count']:,} clones")
    q = 0.0
    if v.get("category") in ("high_quality", "professional", "premade"):
        q += 0.5
    if v.get("featured"):
        q += 0.3
    if v.get("use_case") == "advertisement":
        q += 0.2
    s += W["quality"] * min(1.0, q)
    if (v.get("rate") or 1.0) > 1.0:
        s -= 0.05
        why.append("custom rate")
    if v.get("in_account"):
        s += 0.03
        why.append("already in account")
    return round(max(0.0, min(1.0, s)), 4), why


# --------------------------------------------------------------------------- voice settings


def voice_settings_for(spec: VoiceSpec) -> dict:
    base = {"posh": (0.65, 0.20), "energetic": (0.32, 0.45), "happy": (0.38, 0.35), "warm": (0.55, 0.20),
            "calm": (0.72, 0.05), "narrator": (0.62, 0.12), "conversational": (0.45, 0.20),
            "authoritative": (0.66, 0.15), "playful": (0.35, 0.40)}.get(spec.delivery, (0.5, 0.2))
    e = (int(spec.energy) - 3)
    stability = min(0.85, max(0.2, base[0] - 0.05 * e))
    style = min(0.7, max(0.0, base[1] + 0.05 * e))
    speed = {"slow": 0.92, "medium": 1.0, "fast": 1.08}.get(spec.pace, 1.0)
    if spec.delivery == "energetic" and spec.pace != "slow":
        speed += 0.02
    return {"stability": round(stability, 2), "similarity_boost": 0.75, "style": round(style, 2),
            "use_speaker_boost": True, "speed": round(min(1.2, max(0.7, speed)), 2)}


# --------------------------------------------------------------------------- data access (cached)
_ACCOUNT_CACHE: dict[str, Any] = {"ts": 0.0, "voices": None}
_OWNERS: dict[str, str] = {}  # library voice_id -> public_owner_id (for add-at-render)


def _cache_dir() -> Path:
    d = Path(get_settings().runs_dir) / "voice_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _spec_key(spec: VoiceSpec) -> str:
    raw = json.dumps({k: getattr(spec, k) for k in ("gender", "age", "accent", "language", "delivery")}, sort_keys=True)
    return hashlib.sha1(raw.lower().encode()).hexdigest()[:16]


def _library_queries(spec: VoiceSpec) -> list[dict]:
    base: dict[str, Any] = {"language": _norm(spec.language) or None, "sort": "cloned_by_count", "page_size": 40}
    if spec.gender in ("female", "male"):
        base["gender"] = spec.gender
    acc = accent_key(spec.accent) if _norm(spec.language) in ("en", "") else ""
    qs = [dict(base, age=spec.age, accent=acc or None),
          dict(base, accent=acc or None),
          dict(base, search=DELIVERY_SEARCH.get(spec.delivery))]
    if acc:
        qs.append(dict(base, age=spec.age))
    return qs


async def _library_candidates(client: el.ElevenLabsClient, spec: VoiceSpec) -> list[dict]:
    path = _cache_dir() / f"{_spec_key(spec)}.json"
    try:
        if path.exists():
            d = json.loads(path.read_text())
            if time.time() - float(d.get("ts", 0)) < CACHE_TTL_S and d.get("voices"):
                return d["voices"]
    except Exception:
        pass
    results = await asyncio.gather(*(client.shared_voices(**q) for q in _library_queries(spec)),
                                   return_exceptions=True)
    seen: dict[str, dict] = {}
    errs = [r for r in results if isinstance(r, BaseException)]
    for r in results:
        if isinstance(r, BaseException):
            continue
        for v in r:
            nv = _voice_from_library(v)
            if nv["voice_id"] and nv["voice_id"] not in seen:
                seen[nv["voice_id"]] = nv
    if not seen and errs:
        raise errs[0]
    voices = list(seen.values())
    try:
        path.write_text(json.dumps({"ts": time.time(), "spec": spec.model_dump(), "voices": voices}))
    except Exception as e:  # cache is best-effort
        log.debug("voice cache write failed: %s", e)
    return voices


async def _account_voices(client: el.ElevenLabsClient, force: bool = False) -> list[dict]:
    if not force and _ACCOUNT_CACHE["voices"] is not None and time.time() - _ACCOUNT_CACHE["ts"] < ACCOUNT_TTL_S:
        return _ACCOUNT_CACHE["voices"]
    raw = await client.my_voices()
    voices = [_voice_from_account(v) for v in raw]
    _ACCOUNT_CACHE.update(ts=time.time(), voices=voices)
    return voices


def _lang_ok(spec: VoiceSpec, v: dict) -> bool:
    lang = _norm(spec.language) or "en"
    return v.get("language") == lang or lang in (v.get("languages") or [])


def _gender_ok(spec: VoiceSpec, v: dict) -> bool:
    return spec.gender == "neutral" or not v.get("gender") or v.get("gender") == spec.gender


# --------------------------------------------------------------------------- public API


def _cand(v: dict, score: float) -> dict:
    keys = ("gender", "age", "accent", "language", "descriptive", "use_case", "category", "public_owner_id",
            "in_account", "preview_url", "rate")
    return {"voice_id": v["voice_id"], "name": v.get("name", ""), "match_score": score,
            "labels": {k: v.get(k) for k in keys}}


async def _llm_pick(llm: Any, spec: VoiceSpec, script: Optional[VideoScript], top: list[tuple[float, dict, list]]):
    if llm is None or getattr(llm, "is_mock", False) or len(top) < 2:
        return None
    opts = [{"voice_id": v["voice_id"], "name": v["name"], "score": sc, "gender": v["gender"], "age": v["age"],
             "accent": v["accent"], "descriptive": v["descriptive"], "use_case": v["use_case"],
             "description": v["description"][:160]} for sc, v, _ in top]
    user = json.dumps({"voice_spec": spec.model_dump(), "ad": {
        "title": script.title, "target": script.target, "voiceover": script.voiceover.text[:400]} if script else None,
        "options": opts}, ensure_ascii=False)
    schema = {"type": "object", "properties": {"voice_id": {"type": "string"}, "reason": {"type": "string"}},
              "required": ["voice_id", "reason"], "additionalProperties": False}
    try:
        r = await asyncio.wait_for(llm.complete_json(
            "voice_pick", "You are a casting director for 20-second video ads. Pick the ONE voice from the options "
            "that best fits the voice spec and the target demographic. Reason in one short sentence.",
            user, schema, tier="fast", temperature=0.2, context={"item": "voice_pick"}), timeout=30)
        vid = str((r or {}).get("voice_id") or "")
        if any(v["voice_id"] == vid for _, v, _ in top):
            return vid, str(r.get("reason") or "")[:240]
    except Exception as e:
        log.warning("voice LLM pick failed: %s", type(e).__name__)
    return None


async def match_voice(spec: VoiceSpec, script: Optional[VideoScript] = None, llm: Any = None, *,
                      client: Optional[el.ElevenLabsClient] = None) -> VoiceChoice:
    spec = spec if isinstance(spec, VoiceSpec) else VoiceSpec.model_validate(spec)
    sid = script.id if script is not None else ""
    if client is not None or el.eleven_available():
        try:
            return await _match_eleven(client or el.ElevenLabsClient(), spec, script, llm, sid)
        except Exception as e:
            log.warning("ElevenLabs voice match failed (%s); falling back", str(e)[:200])
    if _fal_available():
        return match_fal_preset(spec, sid)
    return VoiceChoice(script_id=sid, provider="none", language=spec.language,
                       why="no ElevenLabs key (ELEVEN_KEY) and no FAL_KEY: voice-over disabled")


async def _match_eleven(client: el.ElevenLabsClient, spec: VoiceSpec, script, llm, sid: str) -> VoiceChoice:
    lib, acct = await asyncio.gather(_library_candidates(client, spec), _account_voices(client),
                                     return_exceptions=True)
    if isinstance(lib, BaseException) and isinstance(acct, BaseException):
        raise lib
    pool: dict[str, dict] = {}
    for v in (acct if not isinstance(acct, BaseException) else []):
        if _lang_ok(spec, v) and _gender_ok(spec, v):
            pool[v["voice_id"]] = v
    acct_ids = set(pool)
    for v in (lib if not isinstance(lib, BaseException) else []):
        if v["voice_id"] in pool:
            continue
        if _lang_ok(spec, v) and _gender_ok(spec, v):
            v = dict(v, in_account=v.get("in_account") or v["voice_id"] in acct_ids)
            pool[v["voice_id"]] = v
    if not pool:
        raise el.ElevenLabsError(0, f"no voices for {spec.gender}/{spec.language}")
    scored = sorted(((*score_voice(spec, v), v) for v in pool.values()), key=lambda t: -t[0])
    ranked = [(sc, v, why) for sc, why, v in scored]
    best_sc, best, best_why = ranked[0]
    # slot economy: prefer a voice already in the account when it is (nearly) as good
    if not best.get("in_account"):
        for sc, v, why in ranked[1:]:
            if v.get("in_account") and sc >= best_sc - 0.05:
                best_sc, best, best_why = sc, v, why
                break
    top5 = [(best_sc, best, best_why)] + [t for t in ranked if t[1] is not best][:4]
    why = f"{best['name']}: " + "; ".join(best_why) if best_why else best["name"]
    picked = await _llm_pick(llm, spec, script, top5)
    if picked:
        vid, reason = picked
        for sc, v, w in top5:
            if v["voice_id"] == vid:
                best_sc, best = sc, v
                why = f"{v['name']}: {reason} (scored {sc:.2f}: " + "; ".join(w) + ")"
                break
    for _, v, _ in top5:
        if v.get("public_owner_id"):
            _OWNERS[v["voice_id"]] = v["public_owner_id"]
    return VoiceChoice(
        script_id=sid, provider="elevenlabs", voice_id=best["voice_id"], name=best.get("name", ""),
        gender=best.get("gender", ""), age=best.get("age", ""), accent=best.get("accent", ""),
        language=_norm(spec.language) or best.get("language", ""), descriptive=best.get("descriptive", ""),
        use_case=best.get("use_case", ""), preview_url=best.get("preview_url"), match_score=best_sc, why=why,
        candidates=[_cand(v, sc) for sc, v, _ in top5])


# --------------------------------------------------------------------------- fal fallback (preset voices)
# Premade ElevenLabs voices exposed by fal-ai/elevenlabs/tts/multilingual-v2 (name -> gender, age, accent, tags).
# Labels from ElevenLabs' premade voice library (approximate, hand-curated).
FAL_PRESETS: dict[str, tuple[str, str, str, str]] = {
    "Aria": ("female", "middle_aged", "american", "expressive warm social"),
    "Sarah": ("female", "young", "american", "soft professional news calm"),
    "Laura": ("female", "young", "american", "upbeat energetic social happy"),
    "Alice": ("female", "middle_aged", "british", "confident news authoritative posh"),
    "Lily": ("female", "middle_aged", "british", "warm narration posh calm"),
    "Matilda": ("female", "middle_aged", "american", "friendly warm narration"),
    "Jessica": ("female", "young", "american", "expressive playful happy conversational"),
    "Charlotte": ("female", "young", "swedish", "seductive calm"),
    "Roger": ("male", "middle_aged", "american", "confident conversational"),
    "Charlie": ("male", "middle_aged", "australian", "natural conversational casual"),
    "George": ("male", "middle_aged", "british", "warm narration posh"),
    "Callum": ("male", "middle_aged", "transatlantic", "intense characters"),
    "Liam": ("male", "young", "american", "articulate energetic narration"),
    "Will": ("male", "young", "american", "friendly happy social conversational"),
    "Eric": ("male", "middle_aged", "american", "friendly conversational warm"),
    "Chris": ("male", "middle_aged", "american", "casual conversational playful"),
    "Brian": ("male", "middle_aged", "american", "deep narration narrator authoritative"),
    "Daniel": ("male", "middle_aged", "british", "authoritative news posh"),
    "Bill": ("male", "old", "american", "trustworthy narration narrator calm"),
    "River": ("neutral", "middle_aged", "american", "calm conversational relaxed"),
}


def match_fal_preset(spec: VoiceSpec, sid: str = "") -> VoiceChoice:
    want_acc = accent_key(spec.accent)
    ranked = []
    for name, (g, a, acc, tags) in FAL_PRESETS.items():
        v = {"voice_id": name, "name": name, "gender": g, "age": a, "accent": acc, "language": "en",
             "languages": ["en", _norm(spec.language)], "descriptive": tags, "use_case": "", "description": tags,
             "category": "premade", "cloned_by_count": 0, "usage_1y": 0}
        sc, why = score_voice(spec, v)
        if spec.delivery in tags.split():
            sc = min(1.0, sc + 0.05)
        if want_acc and acc == want_acc:
            sc = min(1.0, sc + 0.02)
        ranked.append((sc, v, why))
    ranked.sort(key=lambda t: -t[0])
    sc, v, why = ranked[0]
    note = "" if _norm(spec.language) in ("en", "") else f" (preset voices are English-native; speaking {spec.language})"
    return VoiceChoice(script_id=sid, provider="fal-elevenlabs", voice_id=v["name"], name=v["name"],
                       gender=v["gender"], age=v["age"], accent=v["accent"], language=_norm(spec.language) or "en",
                       descriptive=v["descriptive"], use_case="", preview_url=None, match_score=sc,
                       why=f"fal preset {v['name']}: " + "; ".join(why) + note,
                       candidates=[_cand(x, s) for s, x, _ in ranked[:5]])


def _fal_available() -> bool:
    return bool(secret("FAL_KEY") or (secret("FAL_KEY_ID") and secret("FAL_KEY_SECRET")))


# --------------------------------------------------------------------------- rendering
class VoiceUnavailable(RuntimeError):
    pass


def _served_url(out_path: Path) -> str:
    try:
        rel = Path(out_path).resolve().relative_to(Path(get_settings().runs_dir).resolve())
        return "/runs/" + rel.as_posix()
    except Exception:
        return str(out_path)


async def render_voiceover(script: VideoScript, choice: VoiceChoice, out_path: Path, *,
                           client: Optional[el.ElevenLabsClient] = None) -> Asset:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = (script.voiceover.text or "").strip()
    if not text:
        raise VoiceUnavailable("script has no voice-over text")
    spec = script.voice_spec
    lang = _norm(script.voiceover.language or spec.language) or "en"
    errors: list[str] = []
    if choice.provider == "elevenlabs" and (client is not None or el.eleven_available()):
        try:
            return await _render_eleven(client or el.ElevenLabsClient(), text, lang, spec, choice, out_path)
        except Exception as e:
            errors.append(str(e)[:200])
            log.warning("ElevenLabs TTS failed (%s); trying fal", str(e)[:200])
    if choice.provider in ("elevenlabs", "fal-elevenlabs") and _fal_available():
        preset = choice if choice.provider == "fal-elevenlabs" else match_fal_preset(spec, choice.script_id)
        return await _render_fal(text, spec, preset.name, out_path)
    raise VoiceUnavailable("no voice provider available" + (f": {errors[0]}" if errors else ""))


def _voice_refused(e: Exception) -> bool:
    if not isinstance(e, el.ElevenLabsError):
        return False
    m = str(e).lower()
    return e.status in (400, 401, 403, 404, 422) and "voice" in m


async def _render_eleven(client: el.ElevenLabsClient, text: str, lang: str, spec: VoiceSpec, choice: VoiceChoice,
                         out_path: Path) -> Asset:
    model = el.tts_model()
    settings = voice_settings_for(spec)
    vid = choice.voice_id
    rate = 1.0
    cand = next((c for c in choice.candidates if c.get("voice_id") == vid), None)
    if cand:
        rate = float((cand.get("labels") or {}).get("rate") or 1.0)
    note = ""
    try:
        audio = await client.tts(vid, text, model_id=model, voice_settings=settings, language_code=lang)
    except Exception as e:
        if not _voice_refused(e):
            raise
        # library voice not usable directly -> add it (one slot, at most once per render) or reuse an account voice
        vid, note = await _ensure_voice(client, choice)
        audio = await client.tts(vid, text, model_id=model, voice_settings=settings, language_code=lang)
    out_path.write_bytes(audio)
    cost = el.estimate_cost_usd(len(text), model, rate)
    return Asset(kind="audio", url=_served_url(out_path), model=f"elevenlabs:{model}",
                 prompt=f"{choice.name} ({vid}){note}: {text[:200]}", cost_usd=cost)


async def _ensure_voice(client: el.ElevenLabsClient, choice: VoiceChoice) -> tuple[str, str]:
    acct = await _account_voices(client, force=True)
    ids = {v["voice_id"] for v in acct}
    if choice.voice_id in ids:
        return choice.voice_id, ""
    owner = _OWNERS.get(choice.voice_id) or next(
        ((c.get("labels") or {}).get("public_owner_id") for c in choice.candidates
         if c.get("voice_id") == choice.voice_id), None)
    slots_free = False
    try:
        sub = await client.subscription()
        slots_free = int(sub.get("voice_slots_used") or 0) < int(sub.get("voice_limit") or 0)
    except Exception as e:
        log.warning("subscription check failed: %s", str(e)[:120])
    if owner and slots_free:
        new_id = await client.add_shared_voice(owner, choice.voice_id, f"darwin {choice.name}"[:60])
        _ACCOUNT_CACHE["ts"] = 0.0
        return new_id, " [added to account]"
    for c in choice.candidates:  # best already-added candidate
        if c.get("voice_id") in ids:
            return c["voice_id"], " [slot limit: reused account voice]"
    raise el.ElevenLabsError(0, "library voice not in account and no free voice slot")


async def _render_fal(text: str, spec: VoiceSpec, voice_name: str, out_path: Path) -> Asset:
    import fal_client  # optional dependency, already used by backend/render

    cost = round(len(text) / 1000.0 * FAL_PRICE_PER_1K, 5)
    run_dir = out_path.parent.parent
    reserve = refund = None
    try:
        from backend.render import fal_render as fr
        reserve, refund = fr._reserve, fr._refund
    except Exception:
        pass
    if reserve:
        await reserve(run_dir, cost, f"voiceover {out_path.name}")
    st = voice_settings_for(spec)
    args = {"text": text, "voice": voice_name, "stability": st["stability"],
            "similarity_boost": st["similarity_boost"], "style": st["style"], "speed": st["speed"]}
    try:
        res = await fal_client.subscribe_async(FAL_TTS_ENDPOINT, arguments=args, client_timeout=120)
        url = ((res or {}).get("audio") or {}).get("url")
        if not url:
            raise VoiceUnavailable("fal TTS returned no audio url")
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
            r = await c.get(url)
            r.raise_for_status()
            out_path.write_bytes(r.content)
    except Exception:
        if refund:
            try:
                await refund(run_dir, cost, f"voiceover {out_path.name}")
            except Exception:
                pass
        raise
    return Asset(kind="audio", url=_served_url(out_path), source_url=url, model=f"fal:{FAL_TTS_ENDPOINT}",
                 prompt=f"{voice_name}: {text[:200]}", cost_usd=cost)
