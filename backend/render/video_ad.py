"""The winner's 20-second 16:9 video ad: storyboard (Claude) -> 3 fal shots -> fal voice-over + music -> ffmpeg.

Pipeline (each fal model verified on its https://fal.ai/models/<id>/llms.txt page, 2026-12-12):
  1. storyboard  one smart-tier LLM call (task "video_storyboard"): 3 shots (hook -> product/proof -> payoff),
                 each with a key-image prompt, a motion prompt and an on-screen line, plus a ~45-word voice-over
                 and a music mood. Brand rules apply; digits/banned claims that are not in the approved copy are
                 replaced by the deterministic version (no invented stats).
  2. shots       key image  fal-ai/gemini-25-flash-image (16:9, $0.0398) for shot 1; shots 2-3 use
                            fal-ai/gemini-25-flash-image/edit with shot 1 as the reference so all three look like
                            one campaign. One shared style suffix; no text in any image.
                 animation  fal-ai/minimax/hailuo-2.3/standard/image-to-video (768p, 6 s, $0.28 per clip).
                 A shot whose animation fails falls back to a slow Ken Burns move on its still (ffmpeg).
  3. audio       voice-over fal-ai/elevenlabs/tts/multilingual-v2 ($0.10 / 1000 characters)
                 music bed  fal-ai/stable-audio-25/text-to-audio (22 s instrumental, $0.20) -> ducked under the voice
                            (fal-ai/lyria2, $0.10, hung > 5 min in our test; WINNER_MUSIC_MODEL switches back).
  4. assembly    /usr/bin/ffmpeg: 1920x1080 @ 30 fps, 0.5 s crossfades, drawtext overlays (hook on shot 1, the
                 proof line on shot 2, the headline on shot 3), a 3.5 s brand end card (headline + CTA + product),
                 exactly 20.0 s, H.264 yuv420p + AAC, +faststart, plus a poster JPG.

Every fal call reserves its price in runs/fal_spend.json first (fal_render._reserve) and is refunded on a
failed call. Intermediates are cached in runs/<run_id>/video_ad/<ad_id>/ (not publicly served) and the final
MP4 in runs/<run_id>/assets/<ad_id>_ad20.mp4: the same ad never spends twice unless force=True.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend.models import Ad, Asset, Brief
from backend.render import fal_render
from backend.render.fal_render import (
    FAL_HEADERS, FalBudgetExceeded, _billed_anyway, _download_retry, _refund, _reserve, fal_available,
)

log = logging.getLogger(__name__)

IMAGE_MODEL = "fal-ai/gemini-25-flash-image"
EDIT_MODEL = "fal-ai/gemini-25-flash-image/edit"
I2V_MODEL = "fal-ai/minimax/hailuo-2.3/standard/image-to-video"
TTS_MODEL = "fal-ai/elevenlabs/tts/multilingual-v2"
MUSIC_MODEL = "fal-ai/stable-audio-25/text-to-audio"  # lyria2 ($0.10) hung >5 min in our test

DOC_URLS = {m: f"https://fal.ai/models/{m}/llms.txt" for m in (IMAGE_MODEL, EDIT_MODEL, I2V_MODEL, TTS_MODEL, MUSIC_MODEL)}
MUSIC_PRICES = {"fal-ai/stable-audio-25/text-to-audio": 0.20, "fal-ai/lyria2": 0.10}

# USD, from each model's llms.txt (2026-12-12)
PRICE_IMAGE = 0.0398
# The first ("hero") key frame sets the whole campaign's look: use a top image model for it
# (fal-ai/nano-banana-pro, $0.15/image at 1K/2K per its llms.txt, 2026-12-12); later frames are cheap edits of it.
HERO_IMAGE_MODEL = os.getenv("WINNER_HERO_IMAGE_MODEL") or "fal-ai/nano-banana-pro"
PRICE_HERO = 0.15 if "nano-banana-pro" in HERO_IMAGE_MODEL else PRICE_IMAGE


async def hero_image_call(run_dir, prompt: str, label: str):
    """Hero key frame with the quality model; falls back to the cheap image model if it fails. -> (res, model, price)"""
    try:
        args = {"prompt": prompt, "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"}
        if "nano-banana-pro" in HERO_IMAGE_MODEL:
            args["resolution"] = "2K"
        res = await _fal_call(run_dir, HERO_IMAGE_MODEL, args, PRICE_HERO, label + " (hero)", IMAGE_TIMEOUT_S)
        return res, HERO_IMAGE_MODEL, PRICE_HERO
    except Exception as e:  # noqa: BLE001 - demo-safe fallback
        log.warning("hero image model failed (%s); falling back to %s", type(e).__name__, IMAGE_MODEL)
        res = await _fal_call(run_dir, IMAGE_MODEL, {"prompt": prompt, "aspect_ratio": "16:9", "num_images": 1,
                                                     "output_format": "png"}, PRICE_IMAGE, label, IMAGE_TIMEOUT_S)
        return res, IMAGE_MODEL, PRICE_IMAGE
I2V_PRICES = {  # per 6 s clip
    "fal-ai/minimax/hailuo-2.3/standard/image-to-video": 0.28,
    "fal-ai/minimax/hailuo-2.3-fast/standard/image-to-video": 0.19,
    "fal-ai/minimax/hailuo-02/standard/image-to-video": 0.27,
    "fal-ai/minimax/hailuo-02-fast/image-to-video": 0.102,
}
PRICE_TTS_PER_1K_CHARS = 0.10
LLM_STORYBOARD_EST = 0.03  # one Sonnet call, billed through the LLM cost callback (not fal)

DURATION_S = 20.0
SHOT_S = 6.0
XFADE_S = 0.5
END_CARD_S = 3.5  # 16.5 + 3.5 = 20.0 (3 shots with 2 crossfades = 17.0 s, end card fades in over 0.5 s)
W, H, FPS = 1920, 1080, 30
# client timeouts include queue time behind the account's concurrency limit: be generous
IMAGE_TIMEOUT_S, AUDIO_TIMEOUT_S, VIDEO_TIMEOUT_S = 600, 600, 1500

CREAM, VIOLET, INK = "FBFAF7", "6D4AFF", "1C1830"

FFMPEG = shutil.which("ffmpeg") or "/usr/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/usr/bin/ffprobe"

STYLE_SUFFIX = (
    "Shot on a cinema camera, 16:9 widescreen, soft natural window light with gentle contrast, colour grade of warm "
    "cream highlights, deep ink-navy shadows and one subtle violet accent light, shallow depth of field, "
    "premium editorial commercial photography, calm and uncluttered composition with negative space in the lower "
    "third. Absolutely no text, letters, numbers, code, captions, UI labels, logos, brand marks or watermarks "
    "anywhere in the image; any screens show only abstract shapes and soft glowing lines."
)
MOTION_SUFFIX = (
    " Smooth, slow cinematic camera move, natural subtle motion, consistent lighting, no cuts, "
    "no on-screen text, no logos, no watermarks."
)

VOICES = ["Brian", "Sarah", "George", "Alice", "Daniel", "Charlotte", "Eric", "Jessica"]

Emit = Callable[[str, dict], Awaitable[Any]]


# --------------------------------------------------------------------------- #
# config / estimate
# --------------------------------------------------------------------------- #


def i2v_model() -> str:
    return os.getenv("WINNER_VIDEO_MODEL") or I2V_MODEL


def music_model() -> str:
    return os.getenv("WINNER_MUSIC_MODEL") or MUSIC_MODEL


def winner_video_enabled() -> bool:
    return (os.getenv("WINNER_VIDEO") or "1").strip().lower() not in ("0", "false", "no", "off")


def estimate_winner_ad_cost(vo_chars: int = 320) -> dict:
    """Breakdown of the expected spend for one 20 s ad (fal + the storyboard LLM call)."""
    vid = I2V_PRICES.get(i2v_model(), 0.30)
    items = {
        "key images (hero + 2 gemini edits)": round(PRICE_HERO + 2 * PRICE_IMAGE, 4),
        f"animation (3 x 6 s {i2v_model().split('/')[-3] if i2v_model().count('/') >= 3 else i2v_model()})": round(3 * vid, 4),
        "voice-over (elevenlabs multilingual-v2)": round(max(vo_chars, 1) / 1000 * PRICE_TTS_PER_1K_CHARS, 4),
        f"music bed ({music_model().replace('fal-ai/', '')})": MUSIC_PRICES.get(music_model(), 0.20),
    }
    fal_total = round(sum(items.values()), 4)
    return {"items": items, "fal_usd": fal_total, "llm_usd_est": LLM_STORYBOARD_EST,
            "total_usd": round(fal_total + LLM_STORYBOARD_EST, 4)}


def ad20_path(run_dir: Path, ad_id: str) -> Path:
    return Path(run_dir) / "assets" / f"{ad_id}_ad20.mp4"


def cached_asset(ad: Ad, run_dir: Path) -> Optional[Asset]:
    p = ad20_path(run_dir, ad.id)
    if p.exists() and p.stat().st_size > 0:
        meta = _read_json(_work_dir(run_dir, ad.id) / "result.json") or {}
        # cost_usd = what this video cost when it was made (the caller records it only once per ad)
        return Asset(kind="video", url=fal_render._served_url(run_dir, p.name), model=meta.get("model") or "cached 20 s ad",
                     prompt=meta.get("prompt", ""), cost_usd=float(meta.get("cost_usd") or 0.0))
    return None


# --------------------------------------------------------------------------- #
# storyboard
# --------------------------------------------------------------------------- #

_STR = {"type": "string"}


def _storyboard_schema() -> dict:
    from backend.llm import strict_schema

    return strict_schema({
        "type": "object",
        "properties": {
            "campaign_look": _STR,
            "shots": {"type": "array", "items": {"type": "object", "properties": {
                "beat": _STR, "image_prompt": _STR, "motion_prompt": _STR, "on_screen": _STR}}},
            "voiceover": _STR,
            "voice": {"type": "string", "enum": VOICES},
            "music_mood": _STR,
        },
    })


STORYBOARD_SYSTEM = """You are the creative director turning a winning ad genome into a 20-second 16:9 video ad.
Write exactly 3 shots of about 6 seconds each:
  1. HOOK: the tension or question that stops the scroll (the audience's moment).
  2. PRODUCT / PROOF: the product's idea made visible (the visual motif), concrete and calm.
  3. PAYOFF: the resolved feeling that leads into the call to action.
For every shot give:
  - image_prompt: one photographic key frame (subject, setting, framing, light). The image model renders text
    badly, so the frame must contain NO readable text, numbers, code, UI labels, logos or brand marks: show
    screens, documents and diagrams only as abstract glowing shapes and lines. Real people, real places,
    tactile details. Keep the same protagonist (describe them identically) and the same place across shots.
  - motion_prompt: what moves in 6 seconds (one slow camera move + one subtle subject motion). No cuts.
  - on_screen: the line burned into the video for that shot, max 7 words, in the ad's language.
    Shot 1 = the hook (may shorten the genome hook). Shot 2 = the proof idea, faithful to the approved claim.
    Shot 3 = leave as the headline (it is replaced by the approved headline anyway).
campaign_look: one sentence describing the shared visual look (light, lens, setting) so the 3 frames read as one
  campaign. The house palette is fixed: warm cream highlights, deep ink-navy shadows and one violet accent light.
LANGUAGE: on_screen lines and the voiceover MUST be in the language given as "language" (the language of the approved
  copy), even when the market island speaks another language; adapt the register and the casting to the island.
voiceover: 40-46 words for 20 seconds, spoken naturally, in the register that suits the market island. Open with the hook, carry the approved claim (do not strengthen it), end on the CTA.
voice: the narrator voice that fits (Brian/Eric/Daniel/George = male, Sarah/Alice/Charlotte/Jessica = female;
  George/Alice/Daniel/Charlotte sound British).
music_mood: an instrumental music brief (genre, tempo, instruments, mood), no vocals.
Brand rules are binding. Never invent statistics, numbers, customer names, logos or testimonials. Do not use any banned claim.
The claim must stay exactly as approved: you may paraphrase it more cautiously, never more strongly."""


def _brief_ctx(brief: Brief) -> dict:
    return {"product": brief.product, "brand": brief.brand, "brand_rules": list(brief.brand_rules),
            "banned_claims": list(brief.banned_claims), "audience_notes": brief.audience_notes}


def _ad_ctx(ad: Ad) -> dict:
    return {"id": ad.id, "island": ad.island, "headline": ad.headline, "script": ad.script,
            "genome": ad.genome.model_dump(mode="json"), "species_name": ad.species_name}


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def _language(ad: Ad) -> str:
    text = ad.headline + ad.script
    if re.search(r"[\u3040-\u30ff]", text):
        return "Japanese"
    if _CJK.search(text):
        return "the language of the approved copy (CJK)"
    return "English"


def _words(s: str) -> list[str]:
    if _CJK.search(s or ""):  # no spaces: ~2.5 characters per spoken 'word'
        n = len(re.sub(r"\s+", "", s))
        return ["w"] * int(n / 2.5)
    return [w for w in re.split(r"\s+", s.strip()) if w]


def _fits(s: str, max_words: int, max_chars: int) -> bool:
    return len(s.split()) <= max_words and len(s) <= max_chars


def _short(s: str, max_words: int = 9, max_chars: int = 56) -> str:
    """A burn-in line that never stops mid-phrase: the whole line, else its first sentence/clause, else ""."""
    s = re.sub(r"\s+", " ", (s or "").strip()).strip('"“”')
    if _CJK.search(s):
        return s if len(s) <= 24 else ""
    if _fits(s, max_words, max_chars):
        return s
    for part in re.split(r"(?<=[.!?])\s+|\s+[—–-]\s+|;\s+", s):
        part = part.strip()
        if part and _fits(part, max_words, max_chars) and len(part.split()) >= 2:
            return part
    return ""


def _first_sentences(text: str, max_words: int) -> str:
    sents = re.split(r"(?<=[.!?。])\s+", text.strip())
    out: list[str] = []
    for s in sents:
        if len(_words(" ".join(out + [s]))) > max_words and out:
            break
        out.append(s)
    if not out and sents:
        out = [" ".join(_words(sents[0])[:max_words]).rstrip(",;:") + "."]
    return " ".join(out)


def mock_storyboard(ctx: dict) -> dict:
    """Deterministic storyboard (MockLLM task "video_storyboard" and the sanitiser's fallback)."""
    ad, brief = ctx.get("ad") or {}, ctx.get("brief") or {}
    g = ad.get("genome") or {}
    product = brief.get("product") or "the product"
    lens = g.get("audience_lens") or "the customer"
    emotion = g.get("emotion") or "quiet confidence"
    motif = g.get("visual_motif") or product
    hook = g.get("hook") or ad.get("headline") or product
    cta = (g.get("cta") or "Find out more").rstrip(".")
    person = f"{lens}, the same person in every shot"
    shots = [
        {"beat": "hook",
         "image_prompt": f"{person}, in their everyday work setting, leaning toward a softly glowing screen "
                         f"in a moment of tension just before {emotion}; medium close-up, eye-level.",
         "motion_prompt": "Slow push-in toward the face; a small frown, eyes scanning the screen.",
         "on_screen": _short(hook) or _short(ad.get("headline") or "") or product},
        {"beat": "product / proof",
         "image_prompt": f"Visual metaphor of {motif}, rendered as abstract glowing lines and nodes reflected near "
                         f"{lens}'s hands at the same desk; close-up, rich detail, no text.",
         "motion_prompt": "Slow lateral dolly; one glowing line brightens while the rest dim.",
         "on_screen": _short(g.get("angle") or "") or _short(g.get("claim") or "") or product},
        {"beat": "payoff",
         "image_prompt": f"{person}, leaning back with a calm smile of {emotion}, the problem solved, warm light in "
                         f"the same room; medium-wide shot.",
         "motion_prompt": "Gentle pull-back; the person exhales and relaxes.",
         "on_screen": ad.get("headline") or product},
    ]
    script = ad.get("script") or ""
    head = hook if hook.endswith(("?", ".", "!")) else hook + "."
    body = _first_sentences(script, max(10, 40 - len(_words(head)) - len(_words(cta))))
    vo = f"{head} {body} {cta}.".replace("..", ".")
    return {
        "campaign_look": f"One campaign: {emotion}, cream and ink palette with violet accent light, 35mm lens.",
        "shots": shots,
        "voiceover": vo,
        "voice": "George" if ad.get("island") == "UK" else "Brian",
        "music_mood": f"Minimal modern instrumental, {emotion}, soft piano and warm synth pads with a light pulse, "
                      f"around 90 bpm, no vocals.",
    }


def _source_text(ad: Ad, brief: Brief) -> str:
    return " ".join([ad.headline, ad.script, *ad.genome.model_dump().values(), brief.product, brief.brand]).lower()


def _invents_numbers(text: str, source: str) -> bool:
    return any(n not in source for n in re.findall(r"\d+(?:[.,]\d+)?", text or ""))


def _banned(text: str, brief: Brief) -> bool:
    t = (text or "").lower()
    return any(b and b.lower() in t for b in brief.banned_claims)


def sanitize_storyboard(sb: dict, ad: Ad, brief: Brief) -> dict:
    """Make the LLM output safe and well-formed; any unsafe field falls back to the deterministic version."""
    base = mock_storyboard({"ad": _ad_ctx(ad), "brief": _brief_ctx(brief)})
    src = _source_text(ad, brief)
    out = dict(base)
    shots = [s for s in (sb.get("shots") or []) if isinstance(s, dict) and s.get("image_prompt")]
    if len(shots) >= 3:
        out["shots"] = []
        for i, s in enumerate(shots[:3]):
            fb = base["shots"][i]
            line = _short(str(s.get("on_screen") or ""))
            if (not line or _invents_numbers(line, src) or _banned(line, brief)
                    or bool(_CJK.search(line)) != bool(_CJK.search(ad.script))):
                line = fb["on_screen"]
            out["shots"].append({"beat": str(s.get("beat") or fb["beat"]),
                                 "image_prompt": str(s.get("image_prompt")),
                                 "motion_prompt": str(s.get("motion_prompt") or fb["motion_prompt"]),
                                 "on_screen": line})
    out["shots"][2]["on_screen"] = ad.headline  # the approved headline, verbatim
    vo = re.sub(r"\s+", " ", str(sb.get("voiceover") or "")).strip()
    if (vo and not _invents_numbers(vo, src) and not _banned(vo, brief) and 20 <= len(_words(vo)) <= 70
            and bool(_CJK.search(vo)) == bool(_CJK.search(ad.script))):
        if len(_words(vo)) > 52:
            vo = _first_sentences(vo, 52) or vo
        out["voiceover"] = vo
    if sb.get("voice") in VOICES:
        out["voice"] = sb["voice"]
    for k in ("music_mood", "campaign_look"):
        if str(sb.get(k) or "").strip():
            out[k] = str(sb[k]).strip()
    out["llm"] = "mock" if (sb.get("_mock") or sb.get("_mock_fallback") or not sb) else "claude"
    return out


async def make_storyboard(ad: Ad, brief: Brief, llm: Any) -> dict:
    ctx = {"ad": _ad_ctx(ad), "brief": _brief_ctx(brief), "run_id": ad.run_id}
    user = (
        "Winning ad (approved copy, do not change its claim):\n" + json.dumps(_ad_ctx(ad), ensure_ascii=False, indent=1)
        + "\n\nBrief (brand rules are binding):\n" + json.dumps(_brief_ctx(brief), ensure_ascii=False, indent=1)
        + f"\n\nMarket island: {ad.island}. language: {_language(ad)}. Write the 20-second storyboard."
    )
    sb: dict = {}
    if llm is not None:
        try:
            sb = await llm.complete_json("video_storyboard", STORYBOARD_SYSTEM, user, _storyboard_schema(),
                                         tier="smart", temperature=0.7, context=ctx)
        except Exception as e:  # never block the video on the storyboard
            log.warning("storyboard LLM failed: %s", e)
            sb = {}
    return sanitize_storyboard(sb or {}, ad, brief)


# --------------------------------------------------------------------------- #
# fal calls
# --------------------------------------------------------------------------- #

_SEMS: dict = {}


def _sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _SEMS:
        _SEMS[loop] = asyncio.Semaphore(max(1, int(os.getenv("VIDEO_AD_CONCURRENCY", "4"))))
    return _SEMS[loop]


def _status(e: BaseException) -> Optional[int]:
    return getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)


async def _recover(fal_client: Any, model: str, request_id: Optional[str], extra_s: float = 600) -> Optional[dict]:
    """A client timeout does not cancel the queued fal job (it is billed): keep polling it and fetch its result."""
    if not request_id or not hasattr(fal_client, "status_async") or not hasattr(fal_client, "result_async"):
        return None
    loop = asyncio.get_running_loop()
    end = loop.time() + extra_s
    while loop.time() < end:
        try:
            st = await fal_client.status_async(model, request_id)
            if type(st).__name__ == "Completed":
                if getattr(st, "error", None):
                    return None
                return await fal_client.result_async(model, request_id)
        except Exception as e:
            log.warning("fal recover %s %s: %s", model, request_id, type(e).__name__)
        await asyncio.sleep(3)
    return None


async def _fal_call(run_dir: Path, model: str, args: dict, cost: float, item: str, timeout: float) -> dict:
    """Reserve -> subscribe (retry 429/408/5xx) -> refund on failure (except client timeouts: still billed).

    fal's client_timeout also counts time spent waiting in the account's queue, so timeouts are generous and a
    timed-out job (still running and billed at fal) is recovered by request id instead of being thrown away."""
    import fal_client

    await _reserve(run_dir, cost, f"{item} ({model})")
    try:
        for attempt in range(3):
            rid: dict = {}
            try:
                async with _sem():
                    return await fal_client.subscribe_async(model, arguments=args, headers=FAL_HEADERS,
                                                            client_timeout=timeout,
                                                            on_enqueue=lambda r: rid.setdefault("id", r))
            except Exception as e:
                code = _status(e)
                log.warning("fal %s attempt %d: %s %s", model, attempt + 1, type(e).__name__, code)
                if _billed_anyway(e):
                    got = await _recover(fal_client, model, getattr(e, "request_id", None) or rid.get("id"))
                    if got is not None:
                        return got
                    raise
                if attempt == 2 or not (code in (429, 408) or (isinstance(code, int) and code >= 500)):
                    raise
                await asyncio.sleep(3 * (attempt + 1))
        raise RuntimeError("unreachable")
    except Exception as e:
        if not _billed_anyway(e):
            await _refund(run_dir, cost, item)
        raise


async def _upload(path: Path) -> str:
    import fal_client

    return await fal_client.upload_file_async(str(path))


def _read_json(p: Path) -> Optional[dict]:
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def _work_dir(run_dir: Path, ad_id: str) -> Path:
    return Path(run_dir) / "video_ad" / ad_id


def _have(p: Path) -> bool:
    return p.exists() and p.stat().st_size > 0


# --------------------------------------------------------------------------- #
# ffmpeg helpers
# --------------------------------------------------------------------------- #


def _run(cmd: list[str], timeout: float = 300) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({r.returncode}): {r.stderr[-1200:]}")


async def _ffmpeg(cmd: list[str], timeout: float = 300) -> None:
    await asyncio.to_thread(_run, cmd, timeout)


def probe_duration(p: Path) -> float:
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(p)],
                       capture_output=True, text=True, timeout=30)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _font(pattern: str, fallback: str) -> str:
    try:
        r = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip() and Path(r.stdout.strip()).exists():
            return r.stdout.strip()
    except Exception:
        pass
    return fallback


_FONTS: dict[str, str] = {}


def fonts(text: str = "") -> dict:
    cjk = bool(re.search(r"[぀-ヿ㐀-鿿가-힯]", text))
    key = "cjk" if cjk else "latin"
    if key not in _FONTS:
        if cjk:
            serif = _font("serif:lang=ja:bold", "")
            sans = _font("sans-serif:lang=ja:bold", serif)
            _FONTS[key] = json.dumps({"serif": serif, "sans": sans, "sans_bold": sans})
        else:
            serif = _font("Newsreader:bold", "") if "ewsreader" in _font("Newsreader", "") else ""
            serif = serif or _font("serif:bold", "/usr/share/fonts/noto/NotoSerif-Bold.ttf")
            _FONTS[key] = json.dumps({"serif": serif, "sans": _font("sans-serif", ""),
                                      "sans_bold": _font("sans-serif:bold", "")})
    return json.loads(_FONTS[key])


def _wrap_lines(text: str, width: int, max_lines: int = 3) -> list[str]:
    if re.search(r"[぀-ヿ㐀-鿿]", text):  # CJK: wrap by characters
        width = max(8, width // 2)
        lines = [text[i:i + width] for i in range(0, len(text), width)]
    else:
        lines = textwrap.wrap(text, width=width) or [text]
        if len(lines) == 2:  # balance two lines (no orphan word)
            lines = textwrap.wrap(text, width=max(len(text) // 2 + 6, len(max(text.split(), key=len)))) or lines
            if len(lines) > 2:
                lines = textwrap.wrap(text, width=width)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines


def _esc_path(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _drawtext(textfile: Path, font: str, size: int, color: str, x: str, y: str, alpha: str = "1",
              box: Optional[str] = None, border: int = 0, shadow: bool = True) -> str:
    parts = [f"fontfile='{_esc_path(Path(font))}'", f"textfile='{_esc_path(textfile)}'", f"fontsize={size}",
             f"fontcolor=0x{color}", f"x={x}", f"y={y}", f"alpha='{alpha}'"]
    if box:
        parts += ["box=1", f"boxcolor={box}", f"boxborderw={border}"]
    elif shadow:
        parts += ["shadowcolor=0x000000@0.45", "shadowx=0", "shadowy=2"]
    return "drawtext=" + ":".join(parts)


def _fade_alpha(t_in: float, t_out: float, d: float = 0.35) -> str:
    return (f"if(lt(t,{t_in}),0,if(lt(t,{t_in + d}),(t-{t_in})/{d},"
            f"if(lt(t,{t_out - d}),1,if(lt(t,{t_out}),({t_out}-t)/{d},0))))")


def _overlay_filters(work: Path, idx: int, line: str, kicker: str, headline_style: bool) -> list[str]:
    """Lower-left caption: small violet kicker label + cream serif line(s) on a soft ink panel."""
    f = fonts(line + kicker)
    size = 74 if headline_style else 62
    lines = _wrap_lines(line, 32 if headline_style else 40, 2)
    lh = int(size * 1.22)
    t_in, t_out = (0.5, 5.45) if idx == 0 else (0.7, 5.45)
    alpha = _fade_alpha(t_in, t_out)
    filters = []
    n = len(lines)
    base_y = H - 150 - n * lh  # top of the first line
    kf = work / f"kicker_{idx}.txt"
    kf.write_text(kicker.upper(), encoding="utf-8")
    filters.append(_drawtext(kf, f["sans_bold"] or f["serif"], 26, CREAM, "120", str(base_y - 62), alpha,
                             box=f"0x{VIOLET}@0.95", border=12))
    for j, ln in enumerate(lines):
        tf = work / f"line_{idx}_{j}.txt"
        tf.write_text(ln, encoding="utf-8")
        filters.append(_drawtext(tf, f["serif"], size, CREAM, "120", str(base_y + j * lh), alpha))
    return filters


async def _gradient(work: Path) -> Path:
    """Ink gradient (transparent at 45 % height -> 78 % ink at the bottom) behind the lower-third captions."""
    p = work / f"grad_{W}x{H}.png"
    if not _have(p):
        a = f"255*0.78*pow(clip((Y-{H}*0.45)/({H}*0.55)\\,0\\,1)\\,1.6)"
        await _ffmpeg([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}",
                       "-frames:v", "1", "-vf", f"format=rgba,geq=r=28:g=24:b=48:a='{a}'", str(p)])
    return p


async def _normalize_shot(src: Path, out: Path, work: Path, idx: int, line: str, kicker: str, still: bool) -> None:
    grad = await _gradient(work)
    vf = []
    if still:  # Ken Burns fallback on the key image
        frames = int(SHOT_S * FPS)
        vf.append(f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
                  f"zoompan=z='min(zoom+0.0007,1.13)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}")
        inputs = ["-loop", "1", "-framerate", str(FPS), "-i", str(src)]
    else:
        vf.append(f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},fps={FPS},"
                  f"tpad=stop_mode=clone:stop_duration={SHOT_S}")
        inputs = ["-i", str(src)]
    vf.append("setsar=1")
    text = _overlay_filters(work, idx, line, kicker, headline_style=(idx == 2))
    fc = (f"[0:v]{','.join(vf)}[b];[1:v]format=rgba[g];[b][g]overlay=0:0:format=auto,"
          f"{','.join(text + ['format=yuv420p'])}[v]")
    await _ffmpeg([FFMPEG, "-y", "-loglevel", "error", *inputs, "-loop", "1", "-i", str(grad), "-t", f"{SHOT_S}",
                   "-filter_complex", fc, "-map", "[v]", "-an",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-r", str(FPS), str(out)])


async def _end_card(out: Path, work: Path, headline: str, cta: str, product: str,
                    disclosure: str = "AI-generated video · fal · storyboard by Claude", subtitle: str = "",
                    duration: float = END_CARD_S) -> None:
    f = fonts(headline + cta + product)
    filters = []
    pf = work / "end_product.txt"
    pf.write_text(product.upper(), encoding="utf-8")
    hl = _wrap_lines(headline, 26, 3)
    size, lh = 92, 112
    top = H // 2 - (len(hl) * lh + 46) // 2
    filters.append(_drawtext(pf, f["sans_bold"] or f["serif"], 34, VIOLET, "(w-text_w)/2", str(top - 90),
                             _fade_alpha(0.25, 99), shadow=False))
    # thin violet rule under the product name
    filters.append(f"drawbox=x={W // 2 - 40}:y={top - 34}:w=80:h=4:color=0x{VIOLET}:t=fill")
    for j, ln in enumerate(hl):
        tf = work / f"end_head_{j}.txt"
        tf.write_text(ln, encoding="utf-8")
        filters.append(_drawtext(tf, f["serif"], size, INK, "(w-text_w)/2", str(top + j * lh), _fade_alpha(0.35, 99),
                                 shadow=False))
    cta_y = top + len(hl) * lh + 70
    if subtitle:  # e.g. the Japanese script title, in a CJK font
        sf = work / "end_subtitle.txt"
        sf.write_text(subtitle, encoding="utf-8")
        fs = fonts(subtitle)
        filters.append(_drawtext(sf, fs["serif"] or fs["sans"] or f["serif"], 50, "4A4560", "(w-text_w)/2",
                                 str(top + len(hl) * lh + 14), _fade_alpha(0.5, 99), shadow=False))
        cta_y += 70
    cf = work / "end_cta.txt"
    cf.write_text(cta, encoding="utf-8")
    filters.append(_drawtext(cf, f["sans_bold"] or f["serif"], 40, CREAM, "(w-text_w)/2", str(cta_y),
                             _fade_alpha(0.7, 99), box=f"0x{VIOLET}", border=26))
    df = work / "end_disclosure.txt"
    df.write_text(disclosure, encoding="utf-8")
    filters.append(_drawtext(df, f["sans"] or f["serif"], 22, "8A8698", "(w-text_w)/2", str(H - 70), "1", shadow=False))
    await _ffmpeg([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                   f"color=c=0x{CREAM}:s={W}x{H}:r={FPS}:d={duration}",
                   "-vf", ",".join(filters + ["format=yuv420p"]), "-t", f"{duration}",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(out)])


async def assemble(shots: list[Path], end_card: Path, vo: Optional[Path], music: Optional[Path], out: Path,
                   poster: Path) -> None:
    """Crossfade 3 normalised 6 s shots + end card to exactly 20 s, mix VO over ducked music, encode."""
    inputs: list[str] = []
    for p in [*shots, end_card]:
        inputs += ["-i", str(p)]
    fc = []
    off1 = SHOT_S - XFADE_S
    off2 = off1 + SHOT_S - XFADE_S
    off3 = off2 + SHOT_S - XFADE_S
    fc.append(f"[0:v][1:v]xfade=transition=fade:duration={XFADE_S}:offset={off1}[x1]")
    fc.append(f"[x1][2:v]xfade=transition=fade:duration={XFADE_S}:offset={off2}[x2]")
    fc.append(f"[x2][3:v]xfade=transition=fade:duration={XFADE_S}:offset={off3},"
              f"fade=t=in:st=0:d=0.3,trim=duration={DURATION_S},setpts=PTS-STARTPTS,format=yuv420p[v]")
    n = 4
    a_vo = a_mu = None
    if vo is not None:
        inputs += ["-i", str(vo)]
        vd = probe_duration(vo)
        room = DURATION_S - 0.5 - 0.6  # starts at 0.5 s, ends >= 0.6 s before the end
        tempo = min(1.25, max(1.0, vd / room)) if vd > 0 else 1.0
        fc.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,atempo={tempo:.4f},adelay=500|500,"
                  f"apad=whole_dur={DURATION_S},atrim=0:{DURATION_S},asplit=2[vo][vosc]")
        a_vo = "[vo]"
        n += 1
    if music is not None:
        inputs += ["-i", str(music)]
        fc.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{DURATION_S},asetpts=PTS-STARTPTS,"
                  f"apad=whole_dur={DURATION_S},volume=0.55,afade=t=in:st=0:d=0.6,"
                  f"afade=t=out:st={DURATION_S - 2.2}:d=2.2[mu]")
        a_mu = "[mu]"
        n += 1
    if a_vo and a_mu:
        fc.append("[mu][vosc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450:makeup=1[duck]")
        fc.append("[vo][duck]amix=inputs=2:duration=first:normalize=0[mix]")
        last = "[mix]"
    elif a_vo:
        fc.append("[vosc]anullsink")
        last = a_vo
    elif a_mu:
        last = a_mu
    else:
        fc.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{DURATION_S}[sil]")
        last = "[sil]"
    fc.append(f"{last}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,atrim=0:{DURATION_S}[a]")
    tmp = out.with_suffix(".tmp.mp4")
    await _ffmpeg([FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(fc),
                   "-map", "[v]", "-map", "[a]", "-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "19",
                   "-profile:v", "high", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                   "-t", f"{DURATION_S}", "-movflags", "+faststart", str(tmp)], timeout=600)
    tmp.replace(out)
    await _ffmpeg([FFMPEG, "-y", "-loglevel", "error", "-ss", "14.2", "-i", str(out), "-frames:v", "1",
                   "-q:v", "3", str(poster)])


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #

_locks: dict[str, asyncio.Lock] = {}


async def render_winner_ad(ad: Ad, brief: Brief, run_dir: Path, llm: Any = None, *, emit: Optional[Emit] = None,
                           force: bool = False, script: Any = None, voice: Any = None, voiceover: Optional[Asset] = None,
                           selected_by: Optional[str] = None) -> Asset:
    """Render (or return the cached) 20 s ad for `ad`. Emits only `log` progress lines through `emit`
    (prefix "Winner video:"); the caller records asset_rendered / cost_update. Raises RuntimeError when fal or
    ffmpeg is unavailable, FalBudgetExceeded when the estimate does not fit FAL_BUDGET_USD.

    With `script` (the ad's SELECTED VideoScript, CONTRACT §13) the video is built from that script instead of
    the storyboard: one shot per scene at the script's timings, its on-screen text, its rendered ElevenLabs
    voice-over (`voiceover`, else rendered here with `voice`), music from its music_mood. See script_ad.py."""
    run_dir = Path(run_dir)
    if script is not None:
        from backend.render import script_ad

        lock = _locks.setdefault(f"{run_dir}|{ad.id}|{script.id}|ad20", asyncio.Lock())
        async with lock:
            return await script_ad.render_script_ad(ad, brief, run_dir, script, voice, voiceover, emit=emit,
                                                    force=force, selected_by=selected_by)
    lock = _locks.setdefault(f"{run_dir}|{ad.id}|ad20", asyncio.Lock())
    async with lock:
        return await _render_locked(ad, brief, run_dir, llm, emit, force)


async def _say(emit: Optional[Emit], msg: str, level: str = "info", **extra: Any) -> None:
    log.info("winner video: %s", msg)
    if emit is not None:
        try:
            await emit("log", {"level": level, "message": f"Winner video: {msg}", "winner_video": extra or True})
        except Exception:
            pass


async def _render_locked(ad: Ad, brief: Brief, run_dir: Path, llm: Any, emit: Optional[Emit], force: bool) -> Asset:
    work = _work_dir(run_dir, ad.id)
    final = ad20_path(run_dir, ad.id)
    if not force:
        hit = cached_asset(ad, run_dir)
        if hit:
            return hit
    if not fal_available():
        raise RuntimeError("winner video needs FAL_KEY")
    if not Path(FFMPEG).exists():
        raise RuntimeError("winner video needs ffmpeg")
    if force and work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    fal_render._assets_dir(run_dir)

    est = estimate_winner_ad_cost()
    spent = fal_render.read_spend(run_dir.parent)
    if spent + est["fal_usd"] > fal_render.budget_usd() + 1e-9:
        raise FalBudgetExceeded(f"winner video needs ~${est['fal_usd']:.2f} but ${spent:.2f} of "
                                f"FAL_BUDGET_USD=${fal_render.budget_usd():.2f} is spent")

    cost = 0.0
    used: list[str] = []

    # 1. storyboard (cached)
    sb_path = work / "storyboard.json"
    sb = _read_json(sb_path)
    if not sb:
        await _say(emit, "writing the storyboard…", step="storyboard", done=0, total=10)
        sb = await make_storyboard(ad, brief, llm)
        sb_path.write_text(json.dumps(sb, indent=1, ensure_ascii=False))
    await _say(emit, f"storyboard ready ({sb.get('llm', 'claude')}) — 3 shots, {len(_words(sb['voiceover']))}-word voice-over",
               step="storyboard", done=1, total=10)
    style = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", f"{sb.get('campaign_look', '')} {STYLE_SUFFIX}").strip()
    progress = {"done": 1}

    async def tick(msg: str, step: str) -> None:
        progress["done"] += 1
        await _say(emit, msg, step=step, done=progress["done"], total=10)

    # 2. key images: shot 1 first (reference), then shots 2-3 via edit with shot 1 as the style reference
    async def key_image(i: int, ref_url: Optional[str]) -> tuple[Path, Optional[str], float]:
        nonlocal_cost = 0.0
        meta_p = work / f"shot{i + 1}_image.json"
        img_p = next((p for p in work.glob(f"shot{i + 1}.*") if p.suffix in (".png", ".jpg", ".jpeg", ".webp")), None)
        meta = _read_json(meta_p) or {}
        if img_p and _have(img_p):
            return img_p, meta.get("url"), 0.0
        shot = sb["shots"][i]
        # no hex codes / labels the image model could paint as text
        shot = {**shot, "image_prompt": re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", shot["image_prompt"]).replace("tooltip", "blank glowing marker")}
        prompt = (f"Shot {i + 1} of 3 of one {brief.product} video ad campaign ({shot['beat']}). {shot['image_prompt']} "
                  f"{style}")
        if ref_url:
            prompt = ("Using the reference image only for the campaign's look (same protagonist, wardrobe, location, "
                      "light and colour grade), create a NEW frame with a different composition: " + prompt)
            model, args = EDIT_MODEL, {"prompt": prompt, "image_urls": [ref_url], "aspect_ratio": "16:9",
                                       "num_images": 1, "output_format": "png"}
        if ref_url:
            res = await _fal_call(run_dir, model, args, PRICE_IMAGE, f"ad20 {ad.id} shot{i + 1} image", IMAGE_TIMEOUT_S)
            nonlocal_cost += PRICE_IMAGE
        else:
            res, model, price = await hero_image_call(run_dir, prompt, f"ad20 {ad.id} shot{i + 1} image")
            nonlocal_cost += price
        img = (res.get("images") or [None])[0]
        if not img or not img.get("url"):
            raise RuntimeError("fal returned no image")
        ext = fal_render._ext_from(img["url"], img.get("content_type"), "png")
        img_p = work / f"shot{i + 1}.{ext}"
        if not await _download_retry(img["url"], img_p):
            raise RuntimeError("image download failed")
        meta_p.write_text(json.dumps({"url": img["url"], "model": model, "prompt": prompt}))
        used.append(model)
        return img_p, img["url"], nonlocal_cost

    async def animate(i: int, img_p: Path, img_url: Optional[str]) -> tuple[Path, bool, float]:
        clip = work / f"shot{i + 1}.mp4"
        if _have(clip):
            return clip, False, 0.0
        model = i2v_model()
        price = I2V_PRICES.get(model, 0.30)
        shot = sb["shots"][i]
        try:
            url = img_url or await _upload(img_p)
            res = await _fal_call(run_dir, model, {"prompt": shot["motion_prompt"] + MOTION_SUFFIX, "image_url": url,
                                                   "duration": "6"},
                                  price, f"ad20 {ad.id} shot{i + 1} video", VIDEO_TIMEOUT_S)
            vid = res.get("video") or {}
            if not vid.get("url"):
                raise RuntimeError("fal returned no video")
            if not await _download_retry(vid["url"], clip):
                raise RuntimeError("video download failed")
            used.append(model)
            return clip, False, price
        except FalBudgetExceeded:
            raise
        except Exception as e:
            await _say(emit, f"shot {i + 1}/3 animation failed ({type(e).__name__}); using a slow camera move on the still",
                       level="warn", step="shot", shot=i + 1)
            return img_p, True, 0.0

    async def shot_chain(i: int, ref_url_fut: Optional[asyncio.Future]) -> tuple[Path, bool, float]:
        ref = await ref_url_fut if ref_url_fut is not None else None
        try:
            img_p, url, c1 = await key_image(i, ref)
        except FalBudgetExceeded:
            raise
        except Exception as e:
            if ref is None:
                raise
            await _say(emit, f"shot {i + 1}/3 reference edit failed ({type(e).__name__}); retrying without reference",
                       level="warn", step="image", shot=i + 1)
            img_p, url, c1 = await key_image(i, None)
        if i == 0 and first_ref is not None and not first_ref.done():
            first_ref.set_result(url or await _upload(img_p))
        await tick(f"shot {i + 1}/3 key image ready", "image")
        clip, still, c2 = await animate(i, img_p, url)
        if not still:
            await tick(f"shot {i + 1}/3 animated", "animate")
        return clip, still, c1 + c2

    async def voice() -> tuple[Optional[Path], float]:
        p = work / "vo.mp3"
        if _have(p):
            return p, 0.0
        text = sb["voiceover"]
        price = round(len(text) / 1000 * PRICE_TTS_PER_1K_CHARS, 4)
        try:
            res = await _fal_call(run_dir, TTS_MODEL, {"text": text, "voice": sb.get("voice") or "Brian",
                                                      "stability": 0.45, "similarity_boost": 0.75, "style": 0.2,
                                                      "speed": 1.05},
                                  price, f"ad20 {ad.id} voice-over", AUDIO_TIMEOUT_S)
            url = (res.get("audio") or {}).get("url")
            if not url or not await _download_retry(url, p):
                raise RuntimeError("no audio")
            used.append(TTS_MODEL)
            await tick("voice-over recorded", "voice")
            return p, price
        except FalBudgetExceeded:
            raise
        except Exception as e:
            await _say(emit, f"voice-over failed ({type(e).__name__}); continuing with music only", level="warn")
            return None, 0.0

    async def music() -> tuple[Optional[Path], float]:
        p = next((x for x in work.glob("music.*") if x.suffix in (".wav", ".mp3")), None)
        if p and _have(p):
            return p, 0.0
        model = music_model()
        price = MUSIC_PRICES.get(model, 0.20)
        prompt = sb["music_mood"] + " Instrumental advertising music bed, clean modern mix, steady energy, no vocals."
        args: dict = {"prompt": prompt}
        if "stable-audio" in model:
            args.update({"seconds_total": 22})
        else:
            args["negative_prompt"] = "vocals, singing, speech, low quality, distortion"
        try:
            res = await _fal_call(run_dir, model, args, price, f"ad20 {ad.id} music", AUDIO_TIMEOUT_S)
            url = (res.get("audio") or {}).get("url")
            if not url:
                raise RuntimeError("no audio")
            ext = "mp3" if url.split("?")[0].endswith(".mp3") else "wav"
            p = work / f"music.{ext}"
            if not await _download_retry(url, p):
                raise RuntimeError("music download failed")
            used.append(model)
            await tick("music bed ready", "music")
            return p, price
        except FalBudgetExceeded:
            raise
        except Exception as e:
            await _say(emit, f"music failed ({type(e).__name__}); voice-over only", level="warn")
            return None, 0.0

    first_ref: Optional[asyncio.Future] = asyncio.get_running_loop().create_future()

    async def chain0() -> tuple[Path, bool, float]:
        try:
            return await shot_chain(0, None)
        except BaseException as e:
            if not first_ref.done():
                first_ref.set_exception(e)
            raise

    results = await asyncio.gather(chain0(), shot_chain(1, first_ref), shot_chain(2, first_ref), voice(), music(),
                                   return_exceptions=True)
    for r in results:
        if isinstance(r, FalBudgetExceeded):
            raise r
    shot_res = results[:3]
    for i, r in enumerate(shot_res):
        if isinstance(r, BaseException):
            raise RuntimeError(f"shot {i + 1} failed: {type(r).__name__}: {str(r)[:200]}")
    vo_p, c_vo = results[3] if not isinstance(results[3], BaseException) else (None, 0.0)
    mu_p, c_mu = results[4] if not isinstance(results[4], BaseException) else (None, 0.0)
    cost = round(sum(r[2] for r in shot_res) + c_vo + c_mu, 4)  # type: ignore[index]

    # 4. assembly
    await _say(emit, "assembling 20 s cut (ffmpeg)…", step="assemble", done=9, total=10)
    kicker = brief.product[:40]
    segs = []
    for i, (clip, still, _c) in enumerate(shot_res):  # type: ignore[misc]
        seg = work / f"seg{i + 1}.mp4"
        await _normalize_shot(clip, seg, work, i, sb["shots"][i]["on_screen"], kicker, still)
        segs.append(seg)
    card = work / "endcard.mp4"
    await _end_card(card, work, ad.headline, ad.genome.cta.rstrip("."), brief.product,
                    "AI-generated video · fal" + (" · storyboard by Claude" if sb.get("llm") == "claude" else ""))
    poster = final.with_name(f"{ad.id}_ad20.jpg")
    await assemble(segs, card, vo_p, mu_p, final, poster)
    dur = probe_duration(final)

    # label every model behind the final cut (also the parts reused from the cache)
    models: list[str] = []
    for i, (_clip, still, _c) in enumerate(shot_res):  # type: ignore[misc]
        models.append((_read_json(work / f"shot{i + 1}_image.json") or {}).get("model") or IMAGE_MODEL)
        if not still:
            models.append(i2v_model())
    if vo_p is not None:
        models.append(TTS_MODEL)
    if mu_p is not None:
        models.append(music_model())
    models += used
    model_label = "fal: " + " + ".join(dict.fromkeys(m.replace("fal-ai/", "") for m in models)) + " + ffmpeg"
    prev = _read_json(work / "result.json") or {}
    total_cost = round(cost, 4)
    meta = {"model": model_label, "prompt": json.dumps({k: sb[k] for k in ("shots", "voiceover", "music_mood")},
                                                       ensure_ascii=False)[:4000],
            # cumulative fal spend on this ad's video (all parts, incl. earlier partial attempts)
            "cost_usd": round(total_cost + float(prev.get("cost_usd", 0.0) if not force else 0.0), 4),
            "duration_s": dur, "poster": poster.name, "music": mu_p is not None, "voiceover": vo_p is not None,
            "storyboard_by": sb.get("llm", "claude"), "doc_urls": DOC_URLS}
    (work / "result.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    await _say(emit, f"done — {dur:.1f} s, ${total_cost:.2f} fal", step="done", done=10, total=10)
    return Asset(kind="video", url=fal_render._served_url(run_dir, final.name), model=model_label,
                 prompt=meta["prompt"], cost_usd=meta["cost_usd"])
