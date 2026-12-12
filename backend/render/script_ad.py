"""The winner's 20 s video ad built FROM ITS SELECTED SCRIPT (CONTRACT §13 -> video).

Same house style and fal models as video_ad.py (the storyboard path), but the script decides the cut:
  scenes      one shot per script scene at the script's exact timings. Scene 1's key image via
              fal-ai/gemini-25-flash-image; later scenes via gemini-25-flash-image/edit with scene 1 as the style
              reference (one consistent campaign). Each still is animated with the current i2v model
              (video_ad.i2v_model(), 6 s clip) and trimmed to the scene length; a scene longer than its clip is
              slowed slightly (<= 1.25x) and then holds its last frame. A failed animation -> Ken Burns on the still.
  text        each scene's on_screen_text burned in (ffmpeg drawtext) during that scene; CJK text uses a CJK font
              (Noto Serif/Sans CJK JP via fontconfig). No CJK font installed -> the CJK line is skipped (warn log)
              rather than drawn as tofu boxes.
  voice-over  the script's rendered ElevenLabs voice-over (voiceover_rendered asset); missing -> rendered here with
              backend.voice.render_voiceover(script, VoiceChoice); no voice at all -> the old fal TTS voice.
              Fitted to 20 s: long pauses shortened, atempo up to 1.15, padded with silence.
  music       fal Stable Audio from the script's music_mood, ducked under the voice.
  end card    winner headline + CTA + product (video_ad style); a Japanese script adds its title under the headline.
              Overlaid on the last 2.5 s when the script fills 20 s, else it fills the time after the last scene.
Cache: runs/<run>/video_ad/<ad>/script_<script_id>_<voice key>/ and runs/<run>/assets/<ad>_<script_id>_ad20.mp4
(+ .jpg): keyed on script_id + voice_id, so another selection or voice renders a new video.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from backend.models import Ad, Asset, Brief
from backend.render import fal_render
from backend.render import video_ad as va
from backend.render.fal_render import FalBudgetExceeded, _download_retry, fal_available

log = logging.getLogger(__name__)

END_OVERLAY_S = 2.5   # end card on the last 2.5 s when the script fills the 20 s
CARD_XFADE_S = 0.4
MAX_SLOW = 1.25       # a scene longer than its clip: slow the clip at most this much, then hold the last frame
MAX_TEMPO = 1.15      # voice-over speed-up cap ("about 1.1")
VO_START_S = 0.2

_CJK_RE = re.compile(r"[぀-ヿ㐀-鿿가-힯＀-￯]")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def script_ad_path(run_dir: Path, ad_id: str, script_id: str) -> Path:
    return Path(run_dir) / "assets" / f"{ad_id}_{script_id}_ad20.mp4"


def voice_key(voice: Any, voiceover: Optional[Asset] = None) -> str:
    vid = (getattr(voice, "voice_id", "") or "") if voice is not None else ""
    if not vid and voice is not None and getattr(voice, "provider", "none") != "none":
        vid = getattr(voice, "name", "") or ""
    if not vid and voiceover is not None:
        m = re.search(r"\(([A-Za-z0-9]{12,})\)", voiceover.prompt or "")
        vid = m.group(1) if m else ""
    return re.sub(r"[^A-Za-z0-9_-]", "", vid)[:32] or "novoice"


def script_work_dir(run_dir: Path, ad_id: str, script_id: str, vkey: str) -> Path:
    return Path(run_dir) / "video_ad" / ad_id / f"script_{script_id}_{vkey}"


def voice_short_name(voice: Any) -> str:
    name = (getattr(voice, "name", "") or "").strip() if voice is not None else ""
    return name.split(" - ")[0].strip() or name


def cached_script_asset(ad: Ad, run_dir: Path, script: Any, voice: Any = None,
                        voiceover: Optional[Asset] = None) -> Optional[Asset]:
    p = script_ad_path(run_dir, ad.id, script.id)
    meta = va._read_json(script_work_dir(run_dir, ad.id, script.id, voice_key(voice, voiceover)) / "result.json")
    if meta and va._have(p):
        return Asset(kind="video", url=fal_render._served_url(run_dir, p.name), model=meta.get("model") or "cached 20 s ad",
                     prompt=meta.get("prompt", ""), cost_usd=float(meta.get("cost_usd") or 0.0))
    return None


def estimate_script_ad_cost(n_scenes: int, need_voice: bool = False, vo_chars: int = 200) -> dict:
    vid = va.I2V_PRICES.get(va.i2v_model(), 0.30)
    n = max(1, n_scenes)
    items = {
        "key images (hero + gemini edits)": round(va.PRICE_HERO + (n - 1) * va.PRICE_IMAGE, 4),
        f"animation ({n} x 6 s {va.i2v_model().replace('fal-ai/', '')})": round(n * vid, 4),
        f"music bed ({va.music_model().replace('fal-ai/', '')})": va.MUSIC_PRICES.get(va.music_model(), 0.20),
    }
    if need_voice:
        items["voice-over (fallback fal elevenlabs)"] = round(vo_chars / 1000 * va.PRICE_TTS_PER_1K_CHARS, 4)
    fal_total = round(sum(items.values()), 4)
    return {"items": items, "fal_usd": fal_total, "llm_usd_est": 0.0, "total_usd": fal_total}


def normalize_scenes(script: Any) -> list[dict]:
    """Sorted, contiguous scenes inside 0..20 s (the script's timings, clamped; at most 6)."""
    raw = sorted(list(script.scenes or []), key=lambda s: (float(s.start_s), int(s.idx)))[:6]
    out: list[dict] = []
    t = 0.0
    for s in raw:
        end = min(va.DURATION_S, float(s.end_s))
        if end - t < 0.8:
            continue
        out.append({"idx": len(out), "start": round(t, 3), "end": round(end, 3), "dur": round(end - t, 3),
                    "text": (s.on_screen_text or "").strip(), "visual": s.visual_prompt or s.shot or "",
                    "motion": s.motion_prompt or s.camera or "slow camera move", "shot": s.shot or ""})
        t = end
    if not out:
        raise RuntimeError("script has no usable scenes")
    return out


_CJK_FONTS: dict[str, Optional[dict]] = {}


def cjk_fonts() -> Optional[dict]:
    """Noto CJK JP (serif + sans) via fontconfig, verified to support Japanese; None if none is installed."""
    if "ja" in _CJK_FONTS:
        return _CJK_FONTS["ja"]
    try:
        listing = subprocess.run(["fc-list", ":lang=ja", "file"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        listing = ""
    ja_files = {ln.split(":")[0].strip() for ln in listing.splitlines() if ln.strip()}
    res: Optional[dict] = None
    if ja_files:
        picks = {}
        for key, patterns in (("serif", ["Noto Serif CJK JP:bold", "serif:lang=ja:bold"]),
                              ("sans", ["Noto Sans CJK JP:bold", "sans-serif:lang=ja:bold"])):
            for pat in patterns:
                f = va._font(pat, "")
                if f and f in ja_files:
                    picks[key] = f
                    break
        if not picks:
            picks["serif"] = sorted(ja_files)[0]
        serif = picks.get("serif") or picks.get("sans")
        sans = picks.get("sans") or serif
        res = {"serif": serif, "sans": sans, "sans_bold": sans}
    _CJK_FONTS["ja"] = res
    return res


def _fonts_for(text: str) -> Optional[dict]:
    if _CJK_RE.search(text or ""):
        return cjk_fonts()
    return va.fonts(text)


def _caption_filters(work: Path, idx: int, line: str, kicker: str, t_out: float) -> list[str]:
    if not line or t_out < 0.8:
        return []
    f = _fonts_for(line)
    if f is None:
        return []
    fk = va.fonts(kicker)
    size = 64
    lines = va._wrap_lines(line, 40, 2)
    lh = int(size * 1.3)
    alpha = va._fade_alpha(0.3, t_out, 0.3)
    base_y = va.H - 150 - len(lines) * lh
    kf = work / f"kicker_{idx}.txt"
    kf.write_text(kicker.upper(), encoding="utf-8")
    out = [va._drawtext(kf, fk["sans_bold"] or fk["serif"], 26, va.CREAM, "120", str(base_y - 62), alpha,
                        box=f"0x{va.VIOLET}@0.95", border=12)]
    for j, ln in enumerate(lines):
        tf = work / f"line_{idx}_{j}.txt"
        tf.write_text(ln, encoding="utf-8")
        out.append(va._drawtext(tf, f["serif"], size, va.CREAM, "120", str(base_y + j * lh), alpha))
    return out


async def _scene_segment(src: Path, out: Path, work: Path, sc: dict, kicker: str, still: bool, text_out: float) -> None:
    grad = await va._gradient(work)
    W, H, FPS = va.W, va.H, va.FPS
    dur = sc["dur"]
    if still:
        frames = int(dur * FPS) + 1
        vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
              f"zoompan=z='min(zoom+0.0007,1.13)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}")
        inputs = ["-loop", "1", "-framerate", str(FPS), "-i", str(src)]
    else:
        cd = va.probe_duration(src) or 6.0
        slow = min(MAX_SLOW, dur / cd) if dur > cd + 0.05 else 1.0
        pre = f"setpts={slow:.4f}*PTS," if slow > 1.0 else ""
        vf = (f"{pre}scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},fps={FPS},"
              f"tpad=stop_mode=clone:stop_duration={dur}")
        inputs = ["-i", str(src)]
    text = _caption_filters(work, sc["idx"], sc["text"], kicker, text_out)
    fc = (f"[0:v]{vf},setsar=1[b];[1:v]format=rgba[g];[b][g]overlay=0:0:format=auto,"
          f"{','.join(text + ['format=yuv420p'])}[v]")
    await va._ffmpeg([va.FFMPEG, "-y", "-loglevel", "error", *inputs, "-loop", "1", "-i", str(grad), "-t", f"{dur}",
                      "-filter_complex", fc, "-map", "[v]", "-an",
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-r", str(FPS), str(out)])


async def _fit_voiceover(vo: Path, work: Path) -> tuple[Path, float]:
    """Shorten long pauses, then the tempo needed to end ~0.3 s before 20 s (capped at MAX_TEMPO)."""
    tight = work / "vo_tight.wav"
    await va._ffmpeg([va.FFMPEG, "-y", "-loglevel", "error", "-i", str(vo), "-af",
                      "silenceremove=start_periods=1:start_threshold=-35dB:stop_periods=-1:stop_duration=0.25:"
                      "stop_silence=0.2:stop_threshold=-35dB", "-ar", "48000", str(tight)])
    d = va.probe_duration(tight)
    if d < 1.0:  # over-trimmed (very quiet file): use the original
        tight, d = vo, va.probe_duration(vo)
    room = va.DURATION_S - VO_START_S - 0.3
    tempo = min(MAX_TEMPO, max(1.0, d / room)) if d > 0 else 1.0
    return tight, tempo


async def _assemble(segs: list[Path], card: Path, card_start: float, vo: Optional[Path], vo_tempo: float,
                    music: Optional[Path], out: Path, poster: Path, poster_t: float) -> None:
    D = va.DURATION_S
    inputs: list[str] = []
    for p in segs:
        inputs += ["-i", str(p)]
    inputs += ["-i", str(card)]
    n = len(segs)
    fc = ["".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0,settb=AVTB,fps={va.FPS}[foot]",
          f"[{n}:v]settb=AVTB,fps={va.FPS}[card]",
          f"[foot][card]xfade=transition=fade:duration={CARD_XFADE_S}:offset={card_start:.3f},"
          f"fade=t=in:st=0:d=0.3,trim=duration={D},setpts=PTS-STARTPTS,format=yuv420p[v]"]
    k = n + 1
    a_vo = a_mu = None
    if vo is not None:
        inputs += ["-i", str(vo)]
        ms = int(VO_START_S * 1000)
        fc.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atempo={vo_tempo:.4f},adelay={ms}|{ms},"
                  f"apad=whole_dur={D},atrim=0:{D},afade=t=out:st={D - 0.25}:d=0.25,asplit=2[vo][vosc]")
        a_vo = "[vo]"
        k += 1
    if music is not None:
        inputs += ["-i", str(music)]
        fc.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{D},asetpts=PTS-STARTPTS,"
                  f"apad=whole_dur={D},volume=0.55,afade=t=in:st=0:d=0.6,afade=t=out:st={D - 2.2}:d=2.2[mu]")
        a_mu = "[mu]"
        k += 1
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
        fc.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{D}[sil]")
        last = "[sil]"
    fc.append(f"{last}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,atrim=0:{D}[a]")
    tmp = out.with_suffix(".tmp.mp4")
    await va._ffmpeg([va.FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(fc),
                      "-map", "[v]", "-map", "[a]", "-r", str(va.FPS), "-c:v", "libx264", "-preset", "medium",
                      "-crf", "19", "-profile:v", "high", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                      "-ar", "48000", "-t", f"{D}", "-movflags", "+faststart", str(tmp)], timeout=900)
    tmp.replace(out)
    await va._ffmpeg([va.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{poster_t:.2f}", "-i", str(out), "-frames:v", "1",
                      "-q:v", "3", str(poster)])


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #


async def _resolve_voiceover(run_dir: Path, script: Any, voice: Any, voiceover: Optional[Asset],
                             emit: Any) -> tuple[Optional[Path], float, str]:
    """(path, cost, source): the rendered ElevenLabs voice-over, else render it now, else (None, 0, "")."""
    if voiceover is not None and voiceover.url:
        p = Path(run_dir) / "assets" / Path(voiceover.url).name
        if va._have(p):
            return p, 0.0, "elevenlabs"
    if voice is not None and getattr(voice, "provider", "none") != "none":
        try:
            from backend.voice import render_voiceover

            p = Path(run_dir) / "assets" / f"{script.id}_vo.mp3"
            asset = await render_voiceover(script, voice, p)
            local = Path(run_dir) / "assets" / Path(asset.url).name if asset.url else p
            if va._have(local):
                await va._say(emit, f"voice-over rendered ({voice_short_name(voice)})", step="voice")
                return local, float(asset.cost_usd or 0.0), voice.provider
        except Exception as e:
            await va._say(emit, f"script voice-over failed ({type(e).__name__}); falling back to the fal voice",
                          level="warn", step="voice")
    return None, 0.0, ""


async def render_script_ad(ad: Ad, brief: Brief, run_dir: Path, script: Any, voice: Any = None,
                           voiceover: Optional[Asset] = None, *, emit: Any = None, force: bool = False,
                           selected_by: Optional[str] = None) -> Asset:
    run_dir = Path(run_dir)
    vkey = voice_key(voice, voiceover)
    work = script_work_dir(run_dir, ad.id, script.id, vkey)
    final = script_ad_path(run_dir, ad.id, script.id)
    if not force:
        hit = cached_script_asset(ad, run_dir, script, voice, voiceover)
        if hit:
            return hit
    if not fal_available():
        raise RuntimeError("winner video needs FAL_KEY")
    if not Path(va.FFMPEG).exists():
        raise RuntimeError("winner video needs ffmpeg")
    if force and work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    fal_render._assets_dir(run_dir)

    scenes = normalize_scenes(script)
    n = len(scenes)
    est = estimate_script_ad_cost(n)
    spent = fal_render.read_spend(run_dir.parent)
    if spent + est["fal_usd"] > fal_render.budget_usd() + 1e-9:
        raise FalBudgetExceeded(f"script video needs ~${est['fal_usd']:.2f} but ${spent:.2f} of "
                                f"FAL_BUDGET_USD=${fal_render.budget_usd():.2f} is spent")
    (work / "script.json").write_text(json.dumps(script.model_dump(mode="json"), ensure_ascii=False, indent=1))
    total = 2 * n + 4
    progress = {"done": 0}

    async def tick(msg: str, step: str, level: str = "info") -> None:
        progress["done"] += 1
        await va._say(emit, msg, level=level, step=step, done=min(progress["done"], total - 1), total=total,
                      script_id=script.id)

    await tick(f"building from script “{script.title}” — {n} scenes", "script")
    used: list[str] = []
    style = va.STYLE_SUFFIX

    async def key_image(i: int, ref_url: Optional[str]) -> tuple[Path, Optional[str], float]:
        meta_p = work / f"scene{i + 1}_image.json"
        img_p = next((p for p in work.glob(f"scene{i + 1}.*") if p.suffix in (".png", ".jpg", ".jpeg", ".webp")), None)
        meta = va._read_json(meta_p) or {}
        if img_p and va._have(img_p):
            return img_p, meta.get("url"), 0.0
        vis = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", scenes[i]["visual"]).replace("tooltip", "blank glowing marker")
        prompt = f"Scene {i + 1} of {n} of one {brief.product} video ad campaign. {vis}. {style}"
        if ref_url:
            prompt = ("Using the reference image only for the campaign's look (same people, wardrobe, location, "
                      "light and colour grade), create a NEW frame with a different composition: " + prompt)
            model, args = va.EDIT_MODEL, {"prompt": prompt, "image_urls": [ref_url], "aspect_ratio": "16:9",
                                          "num_images": 1, "output_format": "png"}
        price = va.PRICE_IMAGE
        if ref_url:
            res = await va._fal_call(run_dir, model, args, va.PRICE_IMAGE,
                                     f"ad20 {ad.id} {script.id} scene{i + 1} image", va.IMAGE_TIMEOUT_S)
        else:
            res, model, price = await va.hero_image_call(run_dir, prompt, f"ad20 {ad.id} {script.id} scene{i + 1} image")
        img = (res.get("images") or [None])[0]
        if not img or not img.get("url"):
            raise RuntimeError("fal returned no image")
        ext = fal_render._ext_from(img["url"], img.get("content_type"), "png")
        img_p = work / f"scene{i + 1}.{ext}"
        if not await _download_retry(img["url"], img_p):
            raise RuntimeError("image download failed")
        meta_p.write_text(json.dumps({"url": img["url"], "model": model, "prompt": prompt}, ensure_ascii=False))
        used.append(model)
        return img_p, img["url"], price

    async def animate(i: int, img_p: Path, img_url: Optional[str]) -> tuple[Path, bool, float]:
        clip = work / f"scene{i + 1}.mp4"
        if va._have(clip):
            return clip, False, 0.0
        model = va.i2v_model()
        price = va.I2V_PRICES.get(model, 0.30)
        try:
            url = img_url or await va._upload(img_p)
            res = await va._fal_call(run_dir, model, {"prompt": scenes[i]["motion"].rstrip(".") + "." + va.MOTION_SUFFIX,
                                                      "image_url": url, "duration": "6"},
                                     price, f"ad20 {ad.id} {script.id} scene{i + 1} video", va.VIDEO_TIMEOUT_S)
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
            await va._say(emit, f"scene {i + 1}/{n} animation failed ({type(e).__name__}); slow camera move on the still",
                          level="warn", step="shot", shot=i + 1)
            return img_p, True, 0.0

    first_ref: asyncio.Future = asyncio.get_running_loop().create_future()

    async def chain(i: int) -> tuple[Path, bool, float]:
        try:
            ref = await first_ref if i > 0 else None
            try:
                img_p, url, c1 = await key_image(i, ref)
            except FalBudgetExceeded:
                raise
            except Exception as e:
                if ref is None:
                    raise
                await va._say(emit, f"scene {i + 1}/{n} reference edit failed ({type(e).__name__}); retrying without",
                              level="warn", step="image", shot=i + 1)
                img_p, url, c1 = await key_image(i, None)
            if i == 0 and not first_ref.done():
                first_ref.set_result(url or await va._upload(img_p))
        except BaseException as e:
            if i == 0 and not first_ref.done():
                first_ref.set_exception(e)
            raise
        await tick(f"scene {i + 1}/{n} key image ready", "image")
        clip, still, c2 = await animate(i, img_p, url)
        if not still:
            await tick(f"scene {i + 1}/{n} animated", "animate")
        return clip, still, c1 + c2

    async def voice_track() -> tuple[Optional[Path], float, str]:
        p, c, src = await _resolve_voiceover(run_dir, script, voice, voiceover, emit)
        if p is not None:
            return p, c, src
        # last resort: the old fal voice (no voice provider available at all)
        fp = work / "vo_fal.mp3"
        if va._have(fp):
            return fp, 0.0, "fal"
        text = (script.voiceover.text or "").strip()
        if not text:
            return None, 0.0, ""
        price = round(len(text) / 1000 * va.PRICE_TTS_PER_1K_CHARS, 4)
        g = (script.voice_spec.gender or "").lower()
        try:
            res = await va._fal_call(run_dir, va.TTS_MODEL, {"text": text, "voice": "Sarah" if g == "female" else "Brian",
                                                             "stability": 0.45, "similarity_boost": 0.75, "style": 0.2},
                                     price, f"ad20 {ad.id} {script.id} voice-over", va.AUDIO_TIMEOUT_S)
            url = (res.get("audio") or {}).get("url")
            if not url or not await _download_retry(url, fp):
                raise RuntimeError("no audio")
            used.append(va.TTS_MODEL)
            return fp, price, "fal"
        except FalBudgetExceeded:
            raise
        except Exception as e:
            await va._say(emit, f"voice-over failed ({type(e).__name__}); music only", level="warn")
            return None, 0.0, ""

    async def music() -> tuple[Optional[Path], float]:
        p = next((x for x in work.glob("music.*") if x.suffix in (".wav", ".mp3")), None)
        if p and va._have(p):
            return p, 0.0
        model = va.music_model()
        price = va.MUSIC_PRICES.get(model, 0.20)
        energy = int(getattr(script.voice_spec, "energy", 3) or 3)
        feel = "calm, understated, warm" if energy <= 3 else "bright, driving, upbeat"
        prompt = (f"Instrumental advertising music bed. Mood: {script.music_mood or 'minimal modern electronic'}. "
                  f"{feel}, clean modern mix, steady pulse, leaves room for a voice-over, no vocals.")
        args: dict = {"prompt": prompt}
        if "stable-audio" in model:
            args["seconds_total"] = 22
        else:
            args["negative_prompt"] = "vocals, singing, speech, low quality, distortion"
        try:
            res = await va._fal_call(run_dir, model, args, price, f"ad20 {ad.id} {script.id} music", va.AUDIO_TIMEOUT_S)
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
            await va._say(emit, f"music failed ({type(e).__name__}); voice-over only", level="warn")
            return None, 0.0

    results = await asyncio.gather(*(chain(i) for i in range(n)), voice_track(), music(), return_exceptions=True)
    for r in results:
        if isinstance(r, FalBudgetExceeded):
            raise r
    shot_res = results[:n]
    for i, r in enumerate(shot_res):
        if isinstance(r, BaseException):
            raise RuntimeError(f"scene {i + 1} failed: {type(r).__name__}: {str(r)[:200]}")
    vo_p, c_vo, vo_src = results[n] if not isinstance(results[n], BaseException) else (None, 0.0, "")
    mu_p, c_mu = results[n + 1] if not isinstance(results[n + 1], BaseException) else (None, 0.0)
    cost = round(sum(r[2] for r in shot_res) + c_vo + c_mu, 4)  # type: ignore[index]

    # ------------------------------------------------------------------ assembly
    await va._say(emit, "assembling the 20 s cut from the script (ffmpeg)…", step="assemble", done=total - 1,
                  total=total, script_id=script.id)
    D = va.DURATION_S
    T = scenes[-1]["end"]
    overlay = T >= D - 0.5
    card_start = round(D - END_OVERLAY_S if overlay else max(T - CARD_XFADE_S, 1.0), 3)
    if not overlay:  # the last scene must reach the card's crossfade end
        scenes[-1]["end"] = round(card_start + CARD_XFADE_S, 3)
        scenes[-1]["dur"] = round(scenes[-1]["end"] - scenes[-1]["start"], 3)
    if any(_CJK_RE.search(s["text"]) for s in scenes) and cjk_fonts() is None:
        await va._say(emit, "no CJK font installed (fc-list :lang=ja is empty): Japanese on-screen text skipped",
                      level="warn", step="assemble")
    kicker = brief.product[:40]
    segs = []
    for i, ((clip, still, _c), sc) in enumerate(zip(shot_res, scenes)):  # type: ignore[misc]
        seg = work / f"seg{i + 1}.mp4"
        text_out = min(sc["dur"], card_start - sc["start"]) - 0.1
        await _scene_segment(clip, seg, work, sc, kicker, still, text_out)
        segs.append(seg)
    card = work / "endcard.mp4"
    vname = voice_short_name(voice) if vo_src in ("elevenlabs", "fal-elevenlabs") else ("fal ElevenLabs preset" if vo_src else "")
    by = "crowd + Jev" if (selected_by or "crowd+jev") == "crowd+jev" else "you"
    label = f"AI-generated video · fal · script chosen by {by}" + (f" · voice: {vname}" if vname else "")
    lang = (script.voiceover.language or script.voice_spec.language or "").lower()
    subtitle = script.title if (lang.startswith(("ja", "zh", "ko")) or _CJK_RE.search(script.title or "")) else ""
    if subtitle and _CJK_RE.search(subtitle) and cjk_fonts() is None:
        subtitle = ""
    await va._end_card(card, work, ad.headline, ad.genome.cta.rstrip("."), brief.product, label,
                       subtitle=subtitle, duration=round(D - card_start, 3))
    vo_fit, tempo = (await _fit_voiceover(vo_p, work)) if vo_p is not None else (None, 1.0)
    poster = final.with_name(final.stem + ".jpg")
    mid = scenes[min(1, n - 1)]
    await _assemble(segs, card, card_start, vo_fit, tempo, mu_p, final, poster, (mid["start"] + mid["end"]) / 2)
    dur = va.probe_duration(final)

    models: list[str] = []
    for i, (_clip, still, _c) in enumerate(shot_res):  # type: ignore[misc]
        models.append((va._read_json(work / f"scene{i + 1}_image.json") or {}).get("model") or va.IMAGE_MODEL)
        if not still:
            models.append(va.i2v_model())
    if mu_p is not None:
        models.append(va.music_model())
    models += [m for m in used if m != va.TTS_MODEL]
    vid_label = f"ElevenLabs voice {vname} ({getattr(voice, 'voice_id', '')})" if vo_src == "elevenlabs" and voice is not None \
        else ("fal elevenlabs voice" if vo_src else "no voice")
    model_label = ("fal: " + " + ".join(dict.fromkeys(m.replace("fal-ai/", "") for m in models))
                   + f" + {vid_label} + ffmpeg · script {script.id}")
    meta = {"model": model_label, "prompt": json.dumps({"script_id": script.id, "title": script.title,
                                                        "scenes": scenes, "voiceover": script.voiceover.text,
                                                        "music_mood": script.music_mood}, ensure_ascii=False)[:4000],
            "cost_usd": cost, "duration_s": dur, "poster": poster.name, "script_id": script.id,
            "voice_id": getattr(voice, "voice_id", "") if voice is not None else "", "voice_name": vname,
            "voice_source": vo_src, "vo_tempo": round(tempo, 4), "end_card": "overlay" if overlay else "reserved",
            "card_start_s": card_start, "music": mu_p is not None, "voiceover": vo_p is not None,
            "label": label, "doc_urls": va.DOC_URLS}
    (work / "result.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    await va._say(emit, f"done — {dur:.1f} s from script {script.id}, ${cost:.2f}", step="done", done=total,
                  total=total, script_id=script.id)
    return Asset(kind="video", url=fal_render._served_url(run_dir, final.name), model=model_label,
                 prompt=meta["prompt"], cost_usd=cost)
