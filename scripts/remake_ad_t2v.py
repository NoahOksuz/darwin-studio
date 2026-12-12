"""Side experiment: re-make a cached 20 s winner ad with text-to-video clips instead of key image + i2v.

Everything except the 3 clips is reused from runs/<run>/video_ad/<ad>/ (storyboard, voice-over, music, on-screen
lines, end card, timings, ffmpeg assembly from backend/render/video_ad.py). No LLM / TTS / music calls, no server
calls, no events. New clips + segments go to runs/<run>/video_ad/<ad>/t2v_<model-slug>/; the original files are
only read.

    .venv/bin/python scripts/remake_ad_t2v.py --run run_151910_b1cd --ad ad_96e2e402 \
        --model minimax/h3-max/text-to-video

Model verified on https://fal.ai/models/minimax/h3-max/text-to-video/llms.txt (2026-12-12):
inputs prompt, duration (0.92-15 s, output may run ~0.7 s longer), resolution 480P/768P/1080P,
aspect_ratio, prompt_expansion_mode (required: disabled/balanced/quality), seed, ...; output {video: {url}}.
Price per generated second: $0.05 @480P, $0.08 @768P, $0.16 @1080P.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env", override=False)

from backend.render import video_ad as va  # noqa: E402
from backend.render.fal_render import _download_retry  # noqa: E402

PRICE_PER_S = {"480P": 0.05, "768P": 0.08, "1080P": 0.16}
OVERRUN_S = 0.7  # the model may return up to ~0.7 s more than requested (billed per generated second)
CAP_USD = 2.00


def shot_prompt(sb: dict, i: int) -> str:
    style = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", f"{sb.get('campaign_look', '')} {va.STYLE_SUFFIX}").strip()
    shot = sb["shots"][i]
    img = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", shot["image_prompt"]).replace("tooltip", "blank glowing marker")
    motion = re.sub(r"#[0-9A-Fa-f]{3,8}\b", "", shot["motion_prompt"]).replace("tooltip", "blank glowing marker")
    return f"{img} {motion} {style}{va.MOTION_SUFFIX}"


async def gen_clip(run_dir: Path, ad_id: str, model: str, sb: dict, i: int, out_dir: Path, args) -> tuple[Path, float, float]:
    clip = out_dir / f"shot{i + 1}.mp4"
    if va._have(clip):
        return clip, 0.0, 0.0
    prompt = shot_prompt(sb, i)
    reserve = round((args.duration + OVERRUN_S) * PRICE_PER_S[args.resolution], 4)
    t0 = time.time()
    res = await va._fal_call(run_dir, model, {"prompt": prompt, "duration": args.duration,
                                              "resolution": args.resolution, "aspect_ratio": "16:9",
                                              "prompt_expansion_mode": "disabled"},
                             reserve, f"ad20-t2v {ad_id} shot{i + 1} video", va.VIDEO_TIMEOUT_S)
    vid = (res or {}).get("video") or {}
    if not vid.get("url"):
        raise RuntimeError(f"shot {i + 1}: fal returned no video")
    if not await _download_retry(vid["url"], clip):
        raise RuntimeError(f"shot {i + 1}: download failed")
    dt = time.time() - t0
    actual = round(min(reserve, va.probe_duration(clip) * PRICE_PER_S[args.resolution]), 4)
    if reserve - actual > 1e-4:  # billed per generated second: give back the unused overrun reservation
        await va._refund(run_dir, round(reserve - actual, 4), f"ad20-t2v {ad_id} shot{i + 1} video (overrun unused)")
    reserve = actual
    (out_dir / f"shot{i + 1}.json").write_text(json.dumps(
        {"model": model, "prompt": prompt, "url": vid["url"], "reserved_usd": reserve, "gen_s": round(dt, 1),
         "timings": res.get("timings"), "duration_s": va.probe_duration(clip)}, indent=1))
    print(f"shot {i + 1}: {va.probe_duration(clip):.2f} s clip in {dt:.0f} s", flush=True)
    return clip, reserve, dt


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--ad", required=True)
    ap.add_argument("--model", default="minimax/h3-max/text-to-video")
    ap.add_argument("--duration", type=float, default=6.0)
    ap.add_argument("--resolution", default="768P", choices=list(PRICE_PER_S))
    args = ap.parse_args()

    run_dir = ROOT / "runs" / args.run
    src = va._work_dir(run_dir, args.ad)
    slug = args.model.split("/")[1] if "/" in args.model else args.model
    out_dir = src / f"t2v_{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)
    sb = json.loads((src / "storyboard.json").read_text())
    vo, music, card = src / "vo.mp3", next(src.glob("music.*")), src / "endcard.mp4"
    kicker = (src / "kicker_0.txt").read_text().strip()  # brief.product (uppercased again by the overlay)

    est = 3 * (args.duration + OVERRUN_S) * PRICE_PER_S[args.resolution]
    print(f"worst-case estimate ${est:.3f} (cap ${CAP_USD:.2f})", flush=True)
    if est > CAP_USD:
        raise SystemExit("over the comparison cap; not spending")

    t0 = time.time()
    clips = await asyncio.gather(*(gen_clip(run_dir, args.ad, args.model, sb, i, out_dir, args) for i in range(3)))
    t_gen = time.time() - t0
    cost = round(sum(c[1] for c in clips), 4)

    t1 = time.time()
    segs = []
    for i, (clip, _c, _dt) in enumerate(clips):
        seg = out_dir / f"seg{i + 1}.mp4"
        await va._normalize_shot(clip, seg, out_dir, i, sb["shots"][i]["on_screen"], kicker, still=False)
        segs.append(seg)
    final = run_dir / "assets" / f"{args.ad}_ad20_{slug.replace('-', '')}.mp4"
    poster = final.with_suffix(".jpg")
    await va.assemble(segs, card, vo, music, final, poster)
    t_asm = time.time() - t1
    meta = {"model": args.model, "resolution": args.resolution, "duration_req_s": args.duration,
            "clips_usd": cost, "gen_wall_s": round(t_gen, 1), "assemble_s": round(t_asm, 1),
            "final": str(final), "duration_s": va.probe_duration(final)}
    (out_dir / "result.json").write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
