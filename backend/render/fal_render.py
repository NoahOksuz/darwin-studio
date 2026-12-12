"""fal.ai renderer — "render only survivors".

Follows docs/research/fal.md:
  * queue API via fal_client.subscribe_async(..., client_timeout=...) (never fal.run: 429s)
  * text-to-image  fal-ai/gemini-25-flash-image        ($0.0398 / image)
  * edit           fal-ai/gemini-25-flash-image/edit   (image_urls=[product image])
  * image-to-video fal-ai/minimax/hailuo-02-fast/image-to-video (duration "6" -> ~$0.10)
  * fal CDN URLs expire -> download immediately into runs/<run_id>/assets/
No FAL_KEY -> local SVG placeholder poster (cost 0, model "placeholder").

Budget ledger: runs/fal_spend.json  {"total_usd": float, "items": [...]}
FAL_BUDGET_USD (default 5.0) caps cumulative spend; exceeding it raises FalBudgetExceeded.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

from backend.models import Ad, Asset, Brief

log = logging.getLogger(__name__)

DEFAULT_IMAGE_MODEL = "fal-ai/flux/schnell"  # cheapest (~$0.003/image); FAL_IMAGE_MODEL=fal-ai/gemini-25-flash-image for quality
DEFAULT_EDIT_MODEL = "fal-ai/gemini-25-flash-image/edit"
DEFAULT_VIDEO_MODEL = "fal-ai/minimax/hailuo-02-fast/image-to-video"
DEFAULT_BUDGET_USD = 50.0  # cumulative safety net; per-render confirm above $5 lives in app.py
IMAGE_TIMEOUT_S = 120
VIDEO_TIMEOUT_S = 600
VIDEO_DURATION_S = "6"  # string enum per research note

# Per-unit prices from each model's llms.txt (2026-12-12). Per-MP models assume ~1 MP.
PRICES_USD: dict[str, float] = {
    "fal-ai/gemini-25-flash-image": 0.0398,
    "fal-ai/gemini-25-flash-image/edit": 0.0398,
    "fal-ai/nano-banana": 0.0398,
    "fal-ai/nano-banana/edit": 0.0398,
    "fal-ai/flux/schnell": 0.003,
    "fal-ai/flux-1/schnell": 0.003,
    "fal-ai/z-image/turbo": 0.005,
    "fal-ai/flux-2/flash": 0.005,
    "fal-ai/minimax/hailuo-02-fast/image-to-video": 0.017 * 6,
}
UNKNOWN_MODEL_PRICE = 0.04

# Short CDN retention (we cache locally) and keep payloads out of dashboard history.
FAL_HEADERS = {
    "X-Fal-Object-Lifecycle-Preference": json.dumps({"expiration_duration_seconds": 86400}),
    "X-Fal-Store-IO": "0",
}

IMAGE_EXTS = ("png", "jpg", "jpeg", "webp")


class FalBudgetExceeded(RuntimeError):
    """Raised when a render would push cumulative fal spend over FAL_BUDGET_USD."""


# --------------------------------------------------------------------------- #
# config helpers
# --------------------------------------------------------------------------- #


def fal_available() -> bool:
    return bool(os.getenv("FAL_KEY") or (os.getenv("FAL_KEY_ID") and os.getenv("FAL_KEY_SECRET")))


_SEMS: dict = {}


def _fal_sem():  # one semaphore per event loop (tests use several loops)
    loop = asyncio.get_running_loop()
    if loop not in _SEMS:
        _SEMS[loop] = asyncio.Semaphore(int(os.getenv("FAL_CONCURRENCY", "3")))
    return _SEMS[loop]


def image_model() -> str:
    return os.getenv("FAL_IMAGE_MODEL") or DEFAULT_IMAGE_MODEL


def edit_model() -> str:
    return os.getenv("FAL_EDIT_MODEL") or DEFAULT_EDIT_MODEL


def video_model() -> str:
    return os.getenv("FAL_VIDEO_MODEL") or DEFAULT_VIDEO_MODEL


def budget_usd() -> float:
    try:
        return float(os.getenv("FAL_BUDGET_USD") or DEFAULT_BUDGET_USD)
    except ValueError:
        return DEFAULT_BUDGET_USD


def estimate_render_cost(n: int, model: Optional[str] = None) -> float:
    """Estimated USD for n renders on `model` (default: configured image model)."""
    m = model or image_model()
    return round(max(0, n) * PRICES_USD.get(m, UNKNOWN_MODEL_PRICE), 4)


# --------------------------------------------------------------------------- #
# budget ledger (runs/fal_spend.json)
# --------------------------------------------------------------------------- #

_ledger_lock = asyncio.Lock()


def _ledger_path(run_dir: Path) -> Path:
    return Path(run_dir).parent / "fal_spend.json"


def read_spend(runs_dir: Path) -> float:
    p = Path(runs_dir) / "fal_spend.json"
    try:
        return float(json.loads(p.read_text()).get("total_usd", 0.0))
    except Exception:
        return 0.0


def _load_ledger(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            data.setdefault("total_usd", 0.0)
            data.setdefault("items", [])
            return data
    except Exception:
        pass
    return {"total_usd": 0.0, "items": []}


def _save_ledger(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


async def _reserve(run_dir: Path, cost: float, item: str) -> None:
    """Check budget and record the spend up front (so parallel renders can't overshoot)."""
    path = _ledger_path(run_dir)
    async with _ledger_lock:
        data = _load_ledger(path)
        budget = budget_usd()
        if data["total_usd"] + cost > budget + 1e-9:
            raise FalBudgetExceeded(
                f"fal budget exceeded: spent ${data['total_usd']:.2f} + ${cost:.2f} for {item} "
                f"> FAL_BUDGET_USD=${budget:.2f}. Raise FAL_BUDGET_USD to continue."
            )
        data["total_usd"] = round(data["total_usd"] + cost, 6)
        data["items"].append({"item": item, "usd": cost, "ts": time.time()})
        _save_ledger(path, data)


async def _refund(run_dir: Path, cost: float, item: str) -> None:
    """fal does not bill server errors; undo the reservation when a call fails."""
    path = _ledger_path(run_dir)
    async with _ledger_lock:
        data = _load_ledger(path)
        data["total_usd"] = round(max(0.0, data["total_usd"] - cost), 6)
        data["items"].append({"item": item, "usd": -cost, "ts": time.time(), "note": "refund (failed call)"})
        _save_ledger(path, data)


# --------------------------------------------------------------------------- #
# prompts
# --------------------------------------------------------------------------- #


def build_image_prompt(ad: Ad, brief: Brief) -> str:
    g = ad.genome
    rules = "; ".join(r for r in brief.brand_rules if r)
    return (
        f"Ad campaign photography for {brief.brand}: {brief.product}. "
        f"Key visual: {g.visual_motif}. "
        f"Mood: {g.emotion}. Setting and audience feel: {g.audience_lens}, {ad.island} market. "
        f"Concept line (for mood only, do not render as text): \"{ad.headline}\". "
        f"Cinematic natural light, shallow depth of field, premium editorial look, 16:9 wide composition, "
        f"product hero clearly visible. Minimal or no text in the image, no logos of other brands, "
        f"no watermarks. Brand rules: {rules}."
    )


def build_video_prompt(ad: Ad, brief: Brief) -> str:
    g = ad.genome
    return (
        f"6-second {g.format} ad shot for {brief.product}. Scene: {g.visual_motif}. "
        f"Story beat: {ad.headline}. Mood: {g.emotion}. Slow cinematic camera move, natural subtle motion, "
        f"premium commercial look, consistent lighting, no on-screen text, no logos, no watermarks."
    )


# --------------------------------------------------------------------------- #
# placeholder (offline)
# --------------------------------------------------------------------------- #

ISLAND_HUES = {"UK": 210, "Japan": 345, "US": 30}


def _hue(seed: str) -> int:
    return int(hashlib.sha1(seed.encode()).hexdigest()[:4], 16) % 360


def _wrap(text: str, width: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
        else:
            cur = (cur + " " + w).strip()
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and len(" ".join(lines)) < len(text.strip()):
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines


def render_placeholder_svg(ad: Ad, brief: Brief) -> str:
    h1 = ISLAND_HUES.get(ad.island, _hue(ad.island))
    h2 = (h1 + 40 + _hue(ad.genome.emotion) % 80) % 360
    esc = lambda s: html.escape(str(s), quote=True)  # noqa: E731
    head = _wrap(ad.headline, 34, 3)
    motif = _wrap("Visual: " + ad.genome.visual_motif, 70, 2)
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">',
        "<defs>",
        f'<linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="hsl({h1},55%,22%)"/>'
        f'<stop offset="1" stop-color="hsl({h2},65%,42%)"/></linearGradient>',
        '<radialGradient id="r" cx="0.8" cy="0.2" r="0.6"><stop offset="0" stop-color="#fff" stop-opacity="0.18"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>',
        "</defs>",
        '<rect width="1600" height="900" fill="url(#g)"/>',
        '<rect width="1600" height="900" fill="url(#r)"/>',
        '<g font-family="Helvetica, Arial, sans-serif" fill="#fff">',
        f'<text x="80" y="110" font-size="34" opacity="0.85" font-style="italic">{esc(ad.species_name)}</text>',
        f'<text x="80" y="150" font-size="24" opacity="0.7">{esc(ad.island)} · gen {ad.generation} · '
        f'{esc(ad.genome.emotion)}</text>',
    ]
    y = 330
    for line in head:
        parts.append(f'<text x="80" y="{y}" font-size="72" font-weight="700">{esc(line)}</text>')
        y += 88
    y += 30
    for line in motif:
        parts.append(f'<text x="80" y="{y}" font-size="30" opacity="0.85">{esc(line)}</text>')
        y += 42
    parts += [
        f'<text x="80" y="830" font-size="26" opacity="0.8">{esc(brief.brand)}</text>',
        '<rect x="1180" y="800" width="360" height="50" rx="10" fill="#000" fill-opacity="0.35"/>',
        '<text x="1360" y="834" font-size="22" text-anchor="middle" opacity="0.9">placeholder — no render</text>',
        "</g></svg>",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _assets_dir(run_dir: Path) -> Path:
    d = Path(run_dir) / "assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _served_url(run_dir: Path, filename: str) -> str:
    return f"/runs/{Path(run_dir).name}/assets/{filename}"


def _existing(run_dir: Path, stem: str, exts) -> Optional[Path]:
    d = Path(run_dir) / "assets"
    for ext in exts:
        p = d / f"{stem}.{ext}"
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def _ext_from(url: str, content_type: Optional[str], default: str) -> str:
    if content_type and "/" in content_type:
        sub = content_type.split("/")[1].split(";")[0].strip().lower()
        if sub in ("png", "jpeg", "jpg", "webp", "mp4"):
            return "jpg" if sub == "jpeg" else sub
    tail = url.split("?")[0].rsplit(".", 1)
    if len(tail) == 2 and tail[1].lower() in ("png", "jpg", "jpeg", "webp", "mp4"):
        return "jpg" if tail[1].lower() == "jpeg" else tail[1].lower()
    return default


async def _download(url: str, dest: Path) -> None:
    import httpx

    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
        r = await c.get(url)
        r.raise_for_status()
    dest.write_bytes(r.content)


def _placeholder_asset(ad: Ad, brief: Brief, run_dir: Path, prompt: str, note: str = "") -> Asset:
    path = _assets_dir(run_dir) / f"{ad.id}.svg"
    if not (path.exists() and path.stat().st_size > 0):
        path.write_text(render_placeholder_svg(ad, brief), encoding="utf-8")
    return Asset(kind="image", url=_served_url(run_dir, path.name), source_url=None,
                 model="placeholder" + (f" ({note})" if note else ""), prompt=prompt, cost_usd=0.0)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #


_render_locks: dict[str, asyncio.Lock] = {}


def _billed_anyway(e: BaseException) -> bool:
    """A client-side timeout does not cancel the queued fal job: it still runs and is billed."""
    return type(e).__name__ == "FalClientTimeoutError"


async def _download_retry(url: str, dest: Path, tries: int = 3) -> bool:
    for i in range(tries):
        try:
            await _download(url, dest)
            return True
        except Exception as e:
            log.warning("download of fal result failed (%s), attempt %d/%d", type(e).__name__, i + 1, tries)
            await asyncio.sleep(0.5 * (i + 1))
    return False


async def render_key_image(ad: Ad, brief: Brief, run_dir: Path) -> Asset:
    """Render (or fetch from cache) the 16:9 key image for an ad.

    - cached real render on disk -> returned, no fal call, cost 0
    - no FAL_KEY -> SVG placeholder, cost 0
    - budget would be exceeded -> FalBudgetExceeded
    - fal error before a result -> SVG placeholder (model "placeholder (fal error)"), spend refunded
      (except client timeouts: the queued job still runs and bills, so the charge is kept)
    - fal returned a result but the CDN download failed -> charge kept, asset points at the fal URL
    One render per ad at a time (duplicate ids in a request never bill twice).
    """
    run_dir = Path(run_dir)
    lock = _render_locks.setdefault(f"{run_dir}|{ad.id}", asyncio.Lock())
    async with lock:
        return await _render_key_image_locked(ad, brief, run_dir)


async def _render_key_image_locked(ad: Ad, brief: Brief, run_dir: Path) -> Asset:
    prompt = build_image_prompt(ad, brief)

    cached = _existing(run_dir, ad.id, IMAGE_EXTS)
    if cached:
        return Asset(kind="image", url=_served_url(run_dir, cached.name), model="cached render", prompt=prompt, cost_usd=0.0)

    if not fal_available():
        return _placeholder_asset(ad, brief, run_dir, prompt)

    import fal_client  # lazy: only needed with a key

    use_edit = bool(brief.product_image_url)
    model = edit_model() if use_edit else image_model()
    if "schnell" in model or "z-image" in model or "flux-2" in model:
        # FLUX / Z-Image family: image_size enum instead of aspect_ratio (docs/research/fal.md)
        args: dict = {"prompt": prompt, "num_images": 1, "image_size": "landscape_16_9", "output_format": "jpeg"}
    else:
        args = {"prompt": prompt, "num_images": 1, "aspect_ratio": "16:9", "output_format": "png"}
    if use_edit:
        args["image_urls"] = [brief.product_image_url]
    cost = estimate_render_cost(1, model)

    await _reserve(run_dir, cost, f"image {ad.id} ({model})")  # raises FalBudgetExceeded
    try:
        res = None
        for attempt in range(3):  # fal rate-limits bursts: cap concurrency, retry 429/5xx with backoff
            try:
                async with _fal_sem():
                    res = await fal_client.subscribe_async(model, arguments=args, headers=FAL_HEADERS,
                                                           client_timeout=IMAGE_TIMEOUT_S)
                break
            except Exception as e:
                code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
                log.warning("fal render attempt %d for %s: %s %s", attempt + 1, ad.id, type(e).__name__, code)
                if attempt == 2 or not (code in (429, 408) or (isinstance(code, int) and code >= 500)):
                    raise
                await asyncio.sleep(2 * (attempt + 1))
        img = (res.get("images") or [None])[0]
        if not img or not img.get("url"):
            raise RuntimeError("fal returned no image")
    except FalBudgetExceeded:
        raise
    except Exception as e:  # FalClientHTTPError / FalClientTimeoutError / httpx / anything: demo-safe
        log.warning("fal render failed for %s: %s", ad.id, type(e).__name__)
        if not _billed_anyway(e):
            await _refund(run_dir, cost, f"image {ad.id}")
        return _placeholder_asset(ad, brief, run_dir, prompt, note="fal error")
    # fal produced (and billed) the image: never refund from here on
    ext = _ext_from(img["url"], img.get("content_type"), "png")
    dest = _assets_dir(run_dir) / f"{ad.id}.{ext}"
    if not await _download_retry(img["url"], dest):
        return Asset(kind="image", url=img["url"], source_url=img["url"], model=f"{model} (not downloaded)",
                     prompt=prompt, cost_usd=cost)
    return Asset(kind="image", url=_served_url(run_dir, dest.name), source_url=img["url"],
                 model=model, prompt=prompt, cost_usd=cost)


async def render_winner_video(ad: Ad, brief: Brief, run_dir: Path) -> Asset:
    """Optional 6 s image-to-video for the winner (only when explicitly called; ~$0.10).

    Needs FAL_KEY and an existing real key image. Raises RuntimeError when unavailable
    (the caller should just show the still), FalBudgetExceeded over budget.
    """
    run_dir = Path(run_dir)
    prompt = build_video_prompt(ad, brief)
    stem = f"{ad.id}_video"
    cached = _existing(run_dir, stem, ("mp4",))
    if cached:
        return Asset(kind="video", url=_served_url(run_dir, cached.name), model="cache", prompt=prompt)
    if not fal_available():
        raise RuntimeError("video render needs FAL_KEY (no offline video placeholder)")

    import fal_client

    # first frame: prefer a still fal URL if fresh, else upload the cached still
    image_url = None
    for a in ad.assets:
        if a.kind == "image" and a.source_url:
            image_url = a.source_url
    still = _existing(run_dir, ad.id, IMAGE_EXTS)
    if not image_url:
        if not still:
            still_asset = await render_key_image(ad, brief, run_dir)
            if still_asset.model.startswith("placeholder"):
                raise RuntimeError("no real key image to animate")
            image_url = still_asset.source_url
            still = _existing(run_dir, ad.id, IMAGE_EXTS)
        if not image_url and still:
            image_url = await fal_client.upload_file_async(str(still))
    if not image_url:
        raise RuntimeError("no key image to animate")

    model = video_model()
    cost = estimate_render_cost(1, model)
    await _reserve(run_dir, cost, f"video {ad.id} ({model})")
    try:
        res = await fal_client.subscribe_async(
            model, arguments={"prompt": prompt, "image_url": image_url, "duration": VIDEO_DURATION_S},
            headers=FAL_HEADERS, client_timeout=VIDEO_TIMEOUT_S)
        vid = res.get("video") or {}
        if not vid.get("url"):
            raise RuntimeError("fal returned no video")
    except Exception as e:
        if not _billed_anyway(e):
            await _refund(run_dir, cost, f"video {ad.id}")
        raise
    dest = _assets_dir(run_dir) / f"{stem}.mp4"
    if not await _download_retry(vid["url"], dest):  # billed: keep the charge, point at the fal URL
        return Asset(kind="video", url=vid["url"], source_url=vid["url"], model=f"{model} (not downloaded)",
                     prompt=prompt, cost_usd=cost)
    return Asset(kind="video", url=_served_url(run_dir, dest.name), source_url=vid["url"],
                 model=model, prompt=prompt, cost_usd=cost)
