"""Side experiment: re-make a cached 20 s winner ad with ONE Kling 4.0 multi-shot image-to-video take.

Same approach as scripts/remake_ad_t2v.py: storyboard, voice-over, music, on-screen lines, end card, timings and the
ffmpeg assembly from backend/render/video_ad.py are reused from runs/<run>/video_ad/<ad>/; only the footage changes.
The 3 storyboard shots are generated as a single multi-shot take (one consistent character / set across the cuts),
starting from the original's shot-1 Gemini key image, then cut at the shot boundaries into the 3 x 6 s segments the
original assembly expects. Output cache: runs/<run>/video_ad/<ad>/kling_v4/.

    .venv/bin/python scripts/remake_ad_kling.py --run run_151910_b1cd --ad ad_96e2e402

Model verified on https://fal.ai/models/kling/v4/image-to-video/llms.txt and the queue OpenAPI schema (2026-12-12):
inputs start_image_url (required), prompt (optional), multi_prompt: list[KlingV4Shot{prompt <= 512 chars,
duration: int 1-30}] (video duration = sum of shot durations), duration (int 3-30), resolution 720p/1080p/4k,
hdr (bool), middle_image_urls, end_image_url. No audio option is exposed (any audio track is dropped with -an).
Output {video: {url}}. Price per output second: $0.157 @720p, $0.235 @1080p, $0.549 @4k.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env", override=False)

from backend.render import fal_render as fr  # noqa: E402
from backend.render import video_ad as va  # noqa: E402
from backend.render.fal_render import _download_retry  # noqa: E402

MODEL = "kling/v4/image-to-video"
PRICE_PER_S = {"720p": 0.157, "1080p": 0.235}
CAP_USD = 4.50
SHOT_PROMPT_MAX = 512  # KlingV4Shot.prompt maxLength
STYLE_SHORT = ("Cinematic, warm cream and ink-navy grade, violet accent, shallow focus. No text, letters, "
               "numbers, logos or watermarks; screens show only abstract lines.")


def _clean(s: str) -> str:
    s = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", s).replace("tooltip", "blank glowing marker")
    return re.sub(r"\s+", " ", s).strip()


def _fit(text: str, room: int) -> str:
    """Trim `text` to <= room chars at a clause boundary (; or ,), never mid-word."""
    if len(text) <= room:
        return text
    cut = text[:room]
    for sep in (";", ","):
        k = cut.rfind(sep)
        if k > room * 0.5:
            return cut[:k].rstrip() + "."
    return cut[:cut.rfind(" ")].rstrip(" ,;") + "."


def shot_prompt(sb: dict, i: int) -> str:
    """Shot i = image prompt + motion prompt + shared style (sanitised like video_ad.py), within 512 chars."""
    shot = sb["shots"][i]
    lead = "" if i == 0 else "Cut to: "
    motion = _clean(shot["motion_prompt"])
    tail = f" {motion} {STYLE_SHORT}"
    room = SHOT_PROMPT_MAX - len(lead) - len(tail)
    p = f"{lead}{_fit(_clean(shot['image_prompt']), room)}{tail}"
    assert len(p) <= SHOT_PROMPT_MAX, (i, len(p))
    return p


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--ad", required=True)
    ap.add_argument("--shot-s", type=int, default=6, help="integer seconds per shot (Kling granularity)")
    ap.add_argument("--resolution", default="1080p", choices=list(PRICE_PER_S))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    run_dir = ROOT / "runs" / args.run
    src = va._work_dir(run_dir, args.ad)
    out_dir = src / "kling_v4"
    out_dir.mkdir(parents=True, exist_ok=True)
    sb = json.loads((src / "storyboard.json").read_text())
    vo, music, card = src / "vo.mp3", next(src.glob("music.*")), src / "endcard.mp4"
    kicker = (src / "kicker_0.txt").read_text().strip()
    n = len(sb["shots"])
    shots = [{"prompt": shot_prompt(sb, i), "duration": args.shot_s} for i in range(n)]
    total_s = args.shot_s * n
    res = args.resolution
    cost = round(total_s * PRICE_PER_S[res], 4)
    if cost > CAP_USD and res == "1080p":
        res, cost = "720p", round(total_s * PRICE_PER_S["720p"], 4)
        print("1080p over the cap -> 720p", flush=True)
    print(f"{n} shots x {args.shot_s} s = {total_s} s @ {res}: ${cost:.3f} (cap ${CAP_USD:.2f})", flush=True)
    for s in shots:
        print(len(s["prompt"]), s["prompt"], flush=True)
    if cost > CAP_USD or total_s > 18:
        raise SystemExit("over the cap / length; not spending")
    if args.dry_run:
        return

    final = run_dir / "assets" / f"{args.ad}_ad20_kling.mp4"
    if final.exists():
        raise SystemExit(f"{final} exists; not overwriting")
    take = out_dir / "take.mp4"
    t_gen = 0.0
    if not va._have(take):
        # the project ledger cap (FAL_BUDGET_USD) only needs room for this one call; this script caps it at CAP_USD
        os.environ["FAL_BUDGET_USD"] = str(round(max(fr.budget_usd(), fr._load_ledger(fr._ledger_path(run_dir))["total_usd"] + cost), 4))
        img_url = await va._upload(src / "shot1.png")
        payload = {"start_image_url": img_url, "multi_prompt": shots, "duration": total_s, "resolution": res}
        (out_dir / "request.json").write_text(json.dumps(payload, indent=1))
        t0 = time.time()
        r = await va._fal_call(run_dir, MODEL, payload, cost, f"ad20-kling {args.ad} multi-shot video", 1800)
        t_gen = time.time() - t0
        vid = (r or {}).get("video") or {}
        if not vid.get("url"):
            raise RuntimeError("fal returned no video")
        (out_dir / "response.json").write_text(json.dumps(r, indent=1))
        if not await _download_retry(vid["url"], take):
            raise RuntimeError(f"download failed: {vid['url']}")
        print(f"take: {va.probe_duration(take):.2f} s in {t_gen:.0f} s", flush=True)

    # cut the single take at the shot boundaries -> 3 segments, then the original overlay + assembly
    t1 = time.time()
    segs = []
    for i in range(n):
        part = out_dir / f"part{i + 1}.mp4"
        await va._ffmpeg([va.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{i * args.shot_s}", "-i", str(take),
                          "-t", f"{args.shot_s}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
                          str(part)])
        seg = out_dir / f"seg{i + 1}.mp4"
        await va._normalize_shot(part, seg, out_dir, i, sb["shots"][i]["on_screen"], kicker, still=False)
        segs.append(seg)
    poster = final.with_suffix(".jpg")
    await va.assemble(segs, card, vo, music, final, poster)
    meta = {"model": MODEL, "resolution": res, "shot_s": args.shot_s, "take_s": va.probe_duration(take),
            "video_usd": cost, "gen_wall_s": round(t_gen, 1), "assemble_s": round(time.time() - t1, 1),
            "shot_prompts": [s["prompt"] for s in shots], "final": str(final),
            "duration_s": va.probe_duration(final)}
    (out_dir / "result.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
