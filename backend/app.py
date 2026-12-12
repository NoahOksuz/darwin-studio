"""Darwin Studio HTTP API (CONTRACT §4). Thin layer: every route delegates to `backend.runner.manager`.

Run:  uvicorn backend.app:app --port 8000          (LLM_MODE=mock for a free offline demo)

Extras beyond the contract table (additive):
  * GET /api/runs/{id}/events?follow=false  -> past events only, then the stream ends (tests / curl).
  * GET /api/runs/{id}/replay?follow=...     -> replay always ends at the end of the recorded log.
  * /runs/<path>                             -> files under RUNS_DIR (assets), served dynamically.
  * /  (+ SPA fallback)                      -> frontend/dist when it exists (vote page on one origin).
"""
from __future__ import annotations

import asyncio
import hmac
import os
import json
import logging
import re
import secrets as _secrets
import time
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend import runner as runner_mod
from backend.config import get_settings, secret
from backend.eventlog import EventLog
from backend.models import BreederSettings, Brief, Event

log = logging.getLogger("darwin.app")

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = REPO_ROOT / "frontend" / "dist"
KEEPALIVE_S = 15.0
RENDER_CONFIRM_USD = 5.0

app = FastAPI(title="Darwin Studio", version="1.0")
# Browsers on other origins must not drive the API (the UI is same-origin: built dist, or the Vite proxy).
_CORS = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000"]
_CORS += [o.strip() for o in (os.environ.get("DARWIN_CORS_ORIGINS") or "").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=_CORS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Darwin-Token"])

# Routes anyone in the room may call (the phone vote page).
_PUBLIC_POST = {"/api/vote"}


@app.middleware("http")
async def _presenter_token(request: Request, call_next):  # type: ignore[no-untyped-def]
    """When DARWIN_ADMIN_TOKEN is set, every mutating /api call except the room vote needs it
    (header X-Darwin-Token). Unset = open (localhost-only use)."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/") \
            and request.url.path not in _PUBLIC_POST:
        token = secret("DARWIN_ADMIN_TOKEN")
        if token:
            got = request.headers.get("x-darwin-token") or ""
            if not hmac.compare_digest(got.encode(), token.encode()):
                return JSONResponse({"ok": False, "error": "presenter token required"}, status_code=401)
    return await call_next(request)


@app.on_event("startup")
async def _warm_genebank() -> None:
    """Open the gene bank (TuringDB, ~1 s) at startup so /api/health reports the real backend."""
    if os.environ.get("DARWIN_SKIP_WARMUP"):
        return
    import signal

    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        mgr().genebank  # noqa: B018 - opens the embedded TuringDB engine (main thread)
    except Exception as e:  # never block startup
        log.warning("gene bank warm-up failed: %s", e)
    # The embedded TuringDB engine installs its own SIGINT/SIGTERM handlers, which swallow Ctrl+C and
    # `kill`. Re-install uvicorn's handlers so the server still shuts down cleanly.
    for sig, h in saved.items():
        try:
            if h is not None:
                signal.signal(sig, h)
        except Exception as e:  # pragma: no cover - not main thread etc.
            log.warning("could not restore %s handler: %s", sig, e)


def mgr() -> Any:
    """The RunManager singleton (looked up each call so tests can swap `backend.runner.manager`)."""
    return runner_mod.manager


# --------------------------------------------------------------------------- bodies
class CreateRunBody(BaseModel):
    brief: Optional[dict] = None
    settings: Optional[dict] = None


class ReasonBody(BaseModel):
    reason: str = ""


class AdActionBody(BaseModel):
    ad_id: str
    reason: str = ""


class LockGeneBody(BaseModel):
    gene: str
    value: Optional[str] = None
    reason: str = ""


class SettingsBody(BaseModel):
    settings: dict = Field(default_factory=dict)
    reason: str = ""


class ForkBody(BaseModel):
    generation: int
    reason: str = ""


class RenderBody(BaseModel):
    ad_ids: Optional[list[str]] = None
    confirm_over_budget: bool = False


class WinnerVideoBody(BaseModel):
    ad_id: Optional[str] = None      # default: the run's winner
    force: bool = False              # re-render even if a cached video exists (spends again)
    confirm_over_budget: bool = False
    use_script: bool = True          # build it from the ad's selected script (§13); false = the old storyboard path


class WinnerScriptsBody(BaseModel):   # CONTRACT §13
    ad_id: Optional[str] = None      # default: the run's winner, else the finals leader
    n: int = Field(default=10, ge=1, le=10)
    force: bool = False              # regenerate even if this ad already has scripts (spends again)


class SelectScriptBody(BaseModel):
    ad_id: str
    script_id: str
    reason: str = ""


class ImportBody(BaseModel):
    text: str


class FinishBody(BaseModel):
    winner_id: Optional[str] = None


class VoteBody(BaseModel):
    label: str
    voter_id: str


class DropFindingBody(BaseModel):
    finding_id: str
    reason: str = ""


class ApproveResearchBody(BaseModel):
    brief: Optional[dict] = None   # partial edits: product, brand, audience_notes, brand_rules, banned_claims
    reason: str = ""


class QueryBody(BaseModel):
    name: str
    cypher: Optional[str] = None
    run_id: Optional[str] = None


# --------------------------------------------------------------------------- error mapping
@app.exception_handler(KeyError)
async def _key_error(_req: Request, exc: KeyError) -> JSONResponse:
    msg = exc.args[0] if exc.args else "not found"
    return JSONResponse({"ok": False, "error": str(msg)}, status_code=404)


@app.exception_handler(runner_mod.ConflictError)
async def _conflict(_req: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)


@app.exception_handler(ValueError)
async def _value_error(_req: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


# --------------------------------------------------------------------------- meta
@app.get("/api/health")
async def health() -> dict:
    try:
        h = dict(mgr().health())
    except Exception as e:  # never 500 the health check
        log.warning("health failed: %s", e)
        h = {"ok": False, "error": "health check failed"}
    try:
        h["elevenlabs"] = bool(get_settings().eleven_key_present)  # presence flag only (voice-over, §13)
    except Exception:
        h["elevenlabs"] = False
    # whitelist: never leak anything key-like
    allowed = {"ok", "llm", "mock_llm", "fal", "mirofish", "firecrawl", "genebank", "demo_pacing", "error",
               "research_provider", "elevenlabs"}
    return {k: v for k, v in h.items() if k in allowed}


@app.get("/api/defaults")
async def defaults() -> dict:
    b = Brief(islands=["UK", "US"])  # demo default: two markets (Japan stays available in the form)
    # UI default: the whole workflow runs hands-free (the breeder can still step in at any time)
    st = BreederSettings(auto_approve=True, auto_approve_research=True, auto_finish=True)
    return {"idea": b.idea, "brief": b.model_dump(mode="json"), "settings": st.model_dump(mode="json")}


# --------------------------------------------------------------------------- runs
MAX_POPULATION, MAX_GENERATIONS, MAX_ISLANDS = 30, 20, 6


@app.post("/api/runs")
async def create_run(body: CreateRunBody) -> dict:
    b = body.brief or {}
    if "idea" in b and not str(b.get("idea") or "").strip():
        raise HTTPException(422, "idea is required (the only human input)")
    try:
        pop = int(b.get("population_per_island", 1) or 1)
        gens = int(b.get("generations", 1) or 1)
        n_isl = len(b.get("islands") or [])
    except (TypeError, ValueError):
        raise HTTPException(400, "invalid brief: population_per_island/generations must be integers")
    if not (1 <= pop <= MAX_POPULATION) or not (1 <= gens <= MAX_GENERATIONS) or n_isl > MAX_ISLANDS:
        raise HTTPException(400, f"brief out of bounds: population_per_island 1..{MAX_POPULATION}, "
                                 f"generations 1..{MAX_GENERATIONS}, at most {MAX_ISLANDS} islands")
    try:
        run = await mgr().create_run(body.brief or {}, body.settings or {})
    except Exception as e:  # pydantic validation of brief/settings
        raise HTTPException(400, f"invalid brief/settings: {e}")
    return {"run_id": run.id}


@app.get("/api/runs")
async def list_runs() -> list:
    return await mgr().list_runs()


@app.get("/api/runs/{run_id}/state")
async def run_state(run_id: str) -> dict:
    run = await mgr().get(run_id)
    return run.model_dump(mode="json")


def _sse(ev: Event) -> str:
    return f"id: {ev.seq}\nevent: message\ndata: {json.dumps(ev.model_dump(mode='json'), ensure_ascii=False)}\n\n"


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, from_seq: int = 0, follow: bool = True) -> StreamingResponse:
    elog = mgr().eventlog(run_id)  # KeyError -> 404 before the stream starts

    async def gen() -> AsyncIterator[str]:
        if not follow:
            for ev in list(elog.events):
                if ev.seq >= from_seq:
                    yield _sse(ev)
            return
        q: asyncio.Queue = asyncio.Queue()

        async def pump() -> None:
            try:
                async for ev in elog.subscribe(from_seq):
                    await q.put(ev)
            finally:
                await q.put(None)

        task = asyncio.create_task(pump())
        try:
            yield ": connected\n\n"
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield ": keepalive\n\n"
                    continue
                if ev is None:
                    break
                yield _sse(ev)
        finally:
            task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


@app.get("/api/runs/{run_id}/replay")
async def run_replay(run_id: str, request: Request, speed: float = 5.0, from_seq: int = 0) -> StreamingResponse:
    """Re-stream a recorded log with its original rhythm (gaps capped at 2 s, divided by speed).
    Reads events.jsonl only: no LLM, no network, no gene bank, no state changes."""
    events = [e for e in EventLog.load(run_id) if e.seq >= from_seq]
    if not events and not EventLog.load(run_id):
        raise HTTPException(404, f"no recorded log for {run_id}")
    speed = speed if speed and speed > 0 else 1.0

    async def gen() -> AsyncIterator[str]:
        prev_ts: Optional[float] = None
        for ev in events:
            if prev_ts is not None:
                delay = min(max(ev.ts - prev_ts, 0.0), 2.0) / speed
                if delay > 0:
                    await asyncio.sleep(delay)
            prev_ts = ev.ts
            if await request.is_disconnected():
                return
            yield _sse(ev)
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


@app.post("/api/runs/{run_id}/start")
async def start(run_id: str) -> dict:
    await mgr().start(run_id)
    return {"ok": True}


@app.post("/api/runs/{run_id}/approve")
async def approve(run_id: str, body: Optional[ReasonBody] = None) -> dict:
    ok = await mgr().approve(run_id, (body.reason if body else "") or "")
    if not ok:
        return JSONResponse({"ok": False, "error": "run is not waiting at the gate"}, status_code=409)
    return {"ok": True}


@app.post("/api/runs/{run_id}/research/drop_finding")
async def research_drop_finding(run_id: str, body: DropFindingBody) -> dict:
    await mgr().drop_finding(run_id, body.finding_id, body.reason)
    return {"ok": True}


@app.post("/api/runs/{run_id}/research/approve")
async def research_approve(run_id: str, body: Optional[ApproveResearchBody] = None) -> dict:
    body = body or ApproveResearchBody()
    brief = await mgr().approve_research(run_id, body.brief, body.reason)
    return {"ok": True, "brief": brief.model_dump(mode="json")}


@app.post("/api/runs/{run_id}/veto")
async def veto(run_id: str, body: AdActionBody) -> dict:
    ids = await mgr().veto(run_id, body.ad_id, body.reason)
    return {"ok": True, "vetoed": ids}


@app.post("/api/runs/{run_id}/rescue")
async def rescue(run_id: str, body: AdActionBody) -> dict:
    await mgr().rescue(run_id, body.ad_id, body.reason)
    return {"ok": True}


@app.post("/api/runs/{run_id}/lock_gene")
async def lock_gene(run_id: str, body: LockGeneBody) -> dict:
    await mgr().lock_gene(run_id, body.gene, body.value, body.reason)
    return {"ok": True}


@app.post("/api/runs/{run_id}/settings")
async def set_settings(run_id: str, body: SettingsBody) -> dict:
    try:
        st = await mgr().set_settings(run_id, body.settings, body.reason)
    except KeyError:
        raise
    except Exception as e:
        raise HTTPException(400, f"invalid settings: {e}")
    return {"ok": True, "settings": st.model_dump(mode="json")}


@app.post("/api/runs/{run_id}/fork")
async def fork(run_id: str, body: ForkBody) -> dict:
    child = await mgr().fork(run_id, body.generation, body.reason)
    return {"run_id": child.id}


def _render_targets(run: Any, ad_ids: Optional[list[str]]) -> list[str]:
    """Same default as RunManager.render: finalists, else alive ads of the current generation."""
    if ad_ids is not None:
        return list(ad_ids)
    if run.finals.finalist_ids:
        return list(run.finals.finalist_ids)
    from backend.evolution import ALIVE

    return [a.id for a in run.ads.values() if a.generation == run.current_generation and a.status in ALIVE]


@app.post("/api/runs/{run_id}/render")
async def render(run_id: str, body: Optional[RenderBody] = None) -> Any:
    body = body or RenderBody()
    m = mgr()
    run = await m.get(run_id)
    if run.status == "finished":
        raise runner_mod.ConflictError("run is finished (recorded); fork it to render more")
    ids = list(dict.fromkeys(_render_targets(run, body.ad_ids)))
    for aid in ids:
        if aid not in run.ads:
            raise KeyError(f"unknown ad {aid}")
    try:
        from backend.render.fal_render import estimate_render_cost

        est = float(estimate_render_cost(len(ids)))
    except Exception:
        est = float(await m.estimate_render(run_id, ids))
    if est > RENDER_CONFIRM_USD and not body.confirm_over_budget:
        return JSONResponse({"ok": False, "needs_confirmation": True, "estimated_usd": est}, status_code=409)

    async def _bg() -> None:
        try:
            await m.render(run_id, ids)
        except Exception as e:
            log.warning("render failed for %s: %s", run_id, e)

    asyncio.create_task(_bg(), name=f"render-{run_id}")
    return {"ok": True, "estimated_usd": est, "count": len(ids)}


# --------------------------------------------------------------------------- winner 20 s video ad
def _winner_video_info(m: Any, run: Any, ad_id: Optional[str], use_script: bool = True) -> dict:
    from backend.render import script_ad, video_ad
    from backend.render.fal_render import fal_available

    aid = ad_id or m.winner_id(run.id)
    cached = None
    sel = m.selected_script(run.id, aid) if (use_script and aid and aid in run.ads) else None
    extra: dict = {"script_id": None}
    if sel is not None:
        script, voice, vo, by = sel
        cached = script_ad.cached_script_asset(run.ads[aid], get_settings().runs_dir / run.id, script, voice, vo)
        est = script_ad.estimate_script_ad_cost(len(script.scenes))
        extra = {"script_id": script.id, "script_title": script.title, "selected_by": by,
                 "voice_name": script_ad.voice_short_name(voice) if voice is not None else None}
    else:
        if aid and aid in run.ads:
            cached = video_ad.cached_asset(run.ads[aid], get_settings().runs_dir / run.id)
        est = video_ad.estimate_winner_ad_cost()
    return {"ad_id": aid, "cached": bool(cached), "url": cached.url if cached else None,
            "running": m.winner_video_running(run.id), "fal": fal_available(), "enabled": video_ad.winner_video_enabled(),
            "estimated_usd": est["fal_usd"], "estimate": est, "doc_urls": video_ad.DOC_URLS, **extra}


@app.get("/api/runs/{run_id}/winner/video")
async def winner_video_status(run_id: str, ad_id: Optional[str] = Query(None), use_script: bool = Query(True)) -> dict:
    m = mgr()
    run = await m.get(run_id)
    return {"ok": True, **_winner_video_info(m, run, ad_id, use_script)}


@app.post("/api/runs/{run_id}/winner/video")
async def winner_video(run_id: str, body: Optional[WinnerVideoBody] = None) -> Any:
    """(Re)generate the winner's 20 s video ad. Same ad -> cached, no spend, unless force=true."""
    body = body or WinnerVideoBody()
    m = mgr()
    run = await m.get(run_id)
    info = _winner_video_info(m, run, body.ad_id, body.use_script)
    aid = info["ad_id"]
    if not aid:
        raise runner_mod.ConflictError("no winner yet: finish the run first (or pass ad_id)")
    if aid not in run.ads:
        raise KeyError(f"unknown ad {aid}")
    if info["running"]:
        return JSONResponse({"ok": False, "error": "a winner video is already rendering", "running": True}, status_code=409)
    if info["cached"] and not body.force:
        m.start_winner_video(run_id, aid, use_script=body.use_script)  # records the cached asset if missing; no spend
        return {"ok": True, "cached": True, "estimated_usd": 0.0, "url": info["url"], "ad_id": aid,
                "script_id": info.get("script_id")}
    if not info["fal"]:
        raise runner_mod.ConflictError("fal is not configured (FAL_KEY missing): no video render")
    est = float(info["estimated_usd"])
    if est > RENDER_CONFIRM_USD and not body.confirm_over_budget:
        return JSONResponse({"ok": False, "needs_confirmation": True, "estimated_usd": est}, status_code=409)
    m.start_winner_video(run_id, aid, force=body.force, use_script=body.use_script)
    return {"ok": True, "cached": False, "estimated_usd": est, "estimate": info["estimate"], "ad_id": aid,
            "script_id": info.get("script_id")}


# --------------------------------------------------------------------------- winner video scripts + voice (§13)
_script_tasks: dict[str, asyncio.Task] = {}  # run_id -> the running scripts pipeline / override


def _scripts_running(run_id: str) -> bool:
    t = _script_tasks.get(run_id)
    return t is not None and not t.done()


def _launch_scripts(run_id: str, coro_fn: Any, what: str) -> None:
    from backend import scripts_gen

    m = mgr()

    async def emit(t: str, data: dict) -> Any:
        return await m._emit(run_id, t, data)

    async def _bg() -> None:
        try:
            await coro_fn(emit)
        except Exception as e:
            log.warning("scripts %s failed for %s: %s", what, run_id, e)
            if isinstance(e, scripts_gen.ScriptsPipelineError):
                return  # the pipeline already emitted its {step: "failed"} log
            try:
                await emit("log", {"level": "warn", "scripts": {"step": "failed", "done": 0, "total": 0},
                                   "message": f"Scripts: {what} failed — {type(e).__name__}: {str(e)[:200]}"})
            except Exception:
                pass

    _script_tasks[run_id] = asyncio.create_task(_bg(), name=f"scripts-{what}-{run_id}")


@app.post("/api/runs/{run_id}/winner/scripts")
async def winner_scripts(run_id: str, body: Optional[WinnerScriptsBody] = None) -> Any:
    """Generate 10 x 20 s scripts for the winner, score them (twins + Jev), auto-select, match + render one voice."""
    from backend import scripts_gen

    body = body or WinnerScriptsBody()
    m = mgr()
    run = await m.get(run_id)
    events = m.eventlog(run_id).events
    aid = body.ad_id or scripts_gen.default_ad_id(run, events)
    if not aid:
        raise runner_mod.ConflictError("no winner yet: finish the run first (or pass ad_id)")
    if aid not in run.ads:
        raise KeyError(f"unknown ad {aid}")
    if _scripts_running(run_id):
        return JSONResponse({"ok": False, "error": "a scripts job is already running", "running": True}, status_code=409)
    entry = run.scripts.get(aid)
    if entry is not None and entry.scripts and not body.force:
        return {"ok": True, "ad_id": aid, "cached": True, "selected": entry.selected}
    run_dir = get_settings().runs_dir / run_id
    _launch_scripts(run_id, lambda emit: scripts_gen.run_pipeline(
        run, m.llm, emit, run_dir, ad_id=aid, n=body.n, events=list(m.eventlog(run_id).events)), "generation")
    return {"ok": True, "ad_id": aid, "cached": False}


@app.post("/api/runs/{run_id}/winner/scripts/select")
async def winner_scripts_select(run_id: str, body: SelectScriptBody) -> Any:
    """Human override: re-select a script, re-match its voice and render its voice-over (background)."""
    from backend import scripts_gen

    m = mgr()
    run = await m.get(run_id)
    entry = run.scripts.get(body.ad_id)
    if entry is None or not entry.scripts:
        raise KeyError(f"no scripts for ad {body.ad_id}")
    if body.script_id not in {s.id for s in entry.scripts}:
        raise KeyError(f"unknown script {body.script_id}")
    if _scripts_running(run_id):
        return JSONResponse({"ok": False, "error": "a scripts job is already running", "running": True}, status_code=409)
    run_dir = get_settings().runs_dir / run_id
    _launch_scripts(run_id, lambda emit: scripts_gen.human_select(
        run, m.llm, emit, run_dir, ad_id=body.ad_id, script_id=body.script_id, reason=body.reason), "override")
    return {"ok": True, "ad_id": body.ad_id, "script_id": body.script_id}


# --------------------------------------------------------------------------- finals & vote
@app.post("/api/runs/{run_id}/finals")
async def finals(run_id: str) -> dict:
    f = await mgr().start_finals(run_id)
    return {"finals": f.model_dump(mode="json")}


@app.get("/api/runs/{run_id}/finals/export")
async def finals_export(run_id: str, format: str = Query("text")) -> Response:
    fmt = "csv" if format == "csv" else "text"
    text = await mgr().export_finals(run_id, fmt)
    if fmt == "csv":
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'inline; filename="{run_id}_finalists.csv"'})
    return PlainTextResponse(text)


@app.post("/api/runs/{run_id}/finals/import")
async def finals_import(run_id: str, body: ImportBody) -> Any:
    try:
        n = await mgr().import_brox(run_id, body.text)
    except ImportError:
        return JSONResponse({"ok": False, "error": "brox import module not available"}, status_code=501)
    return {"ok": True, "reactions": n}


@app.post("/api/runs/{run_id}/finish")
async def finish(run_id: str, body: Optional[FinishBody] = None) -> dict:
    wid = await mgr().finish(run_id, body.winner_id if body else None)
    return {"winner_id": wid}


VOTER_COOKIE = "darwin_voter"
VOTES_PER_IP = int(os.environ.get("VOTES_PER_IP") or 40)  # generous: a venue NAT shares one IP
_ip_votes: dict[tuple[str, str], int] = {}


@app.get("/api/vote/current")
async def vote_current(request: Request) -> Any:
    cur = await mgr().current_vote()
    # blind: only label/headline/script/image_url per finalist, never ids or scores
    fin = [{"label": f.get("label"), "headline": f.get("headline"), "script": f.get("script"),
            "image_url": f.get("image_url")} for f in (cur.get("finalists") or [])]
    resp = JSONResponse({"run_id": cur.get("run_id"), "open": bool(cur.get("open")), "finalists": fin})
    if not request.cookies.get(VOTER_COOKIE):
        # server-issued voter id: clearing localStorage does not grant a second vote
        resp.set_cookie(VOTER_COOKIE, _secrets.token_hex(12), max_age=7 * 24 * 3600, httponly=True, samesite="lax")
    return resp


@app.post("/api/vote")
async def vote(body: VoteBody, request: Request) -> Any:
    m = mgr()
    voter = request.cookies.get(VOTER_COOKIE) or body.voter_id
    ip = request.client.host if request.client else "?"
    rid = await m._vote_run_id() if hasattr(m, "_vote_run_id") else None
    key = (str(rid), ip)
    if rid and _ip_votes.get(key, 0) >= VOTES_PER_IP:
        return JSONResponse({"ok": False, "error": "too many votes from this network address"}, status_code=429)
    res = await m.vote(body.label, voter)
    if res.get("ok"):
        if rid:
            _ip_votes[key] = _ip_votes.get(key, 0) + 1
        return res
    err = str(res.get("error", ""))
    code = 409 if (res.get("duplicate") or "closed" in err or "no active" in err) else 400
    return JSONResponse(res, status_code=code)


# --------------------------------------------------------------------------- gene bank
@app.get("/api/genebank/priors")
async def genebank_priors(island: str, audience: Optional[str] = None) -> dict:
    gb = mgr().genebank
    try:
        pri = await _maybe_await(gb.priors(island, audience))
    except Exception as e:
        log.warning("priors failed: %s", e)
        pri = {}
    out: dict = {}
    for k, rows in (pri or {}).items():
        lst = []
        for r in rows or []:
            if isinstance(r, dict):
                lst.append({"value": r.get("value"), "win_rate": r.get("win_rate"), "n": r.get("n")})
            else:
                v, w, n = (list(r) + [None, None, None])[:3]
                lst.append({"value": v, "win_rate": w, "n": n})
        out[k] = lst
    return out


@app.get("/api/genebank/insights")
async def genebank_insights(island: Optional[str] = None, limit: int = 8) -> list:
    """Research insights (findings) that inspired surviving/winning ads across runs (gene bank)."""
    gb = mgr().genebank
    fn = getattr(gb, "prior_insights", None)
    if fn is None:
        return []
    try:
        try:
            rows = await _maybe_await(fn(island, limit=max(1, min(int(limit), 50))))
        except TypeError:
            rows = await _maybe_await(fn(island))
    except Exception as e:
        log.warning("insights failed: %s", e)
        return []
    return [r for r in (rows or []) if isinstance(r, dict)]


@app.get("/api/genebank/graph")
async def genebank_graph(scope: str = "all", run_id: Optional[str] = None, limit: int = 400) -> dict:
    """Gene bank graph view (CONTRACT §9): {nodes, edges, cypher, ms, backend, counts}; empty if unavailable."""
    try:
        return await mgr().graph(scope, run_id or None, limit)
    except Exception as e:
        log.warning("graph failed: %s", e)
        return {"nodes": [], "edges": [], "cypher": "", "ms": 0, "backend": "none", "counts": {}}


@app.get("/api/genebank/lessons")
async def genebank_lessons(island: Optional[str] = None, limit: int = 50) -> list:
    """Lessons distilled from earlier runs (simulated-crowd evidence), across all runs/ideas."""
    try:
        return await mgr().lessons(island or None, limit)
    except Exception as e:
        log.warning("lessons failed: %s", e)
        return []


@app.get("/api/genebank/diff")
async def genebank_diff(a: str = "UK", b: str = "Japan", run_id: Optional[str] = None) -> dict:
    gb = mgr().genebank
    return await _maybe_await(gb.diff_islands(run_id, a, b))


@app.post("/api/genebank/query")
async def genebank_query(body: QueryBody) -> dict:
    res = dict(await mgr().genebank_query(body.name, body.cypher, body.run_id))
    if "backend" not in res:
        res["backend"] = getattr(mgr().genebank, "name", None) or "memory"
    return res


async def _maybe_await(x: Any) -> Any:
    if asyncio.iscoroutine(x) or isinstance(x, asyncio.Future):
        return await x
    return x


# --------------------------------------------------------------------------- static: runs/ and SPA
def _safe_file(base: Path, rel: str) -> Optional[Path]:
    try:
        base = base.resolve()
        p = (base / rel).resolve()
    except Exception:
        return None
    if base != p and base not in p.parents:
        return None
    return p if p.is_file() else None


_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_SAFE_FILE = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,160}$")


@app.get("/runs/{run_id}/assets/{name}", include_in_schema=False)
async def runs_static(run_id: str, name: str) -> FileResponse:
    """Only rendered assets are public (never event logs, server logs, gene bank or ledger files)."""
    if not _SAFE_ID.match(run_id) or not _SAFE_FILE.match(name) or ".." in name:
        raise HTTPException(404, "not found")
    p = _safe_file(get_settings().runs_dir / run_id / "assets", name)
    if p is None:
        raise HTTPException(404, "not found")
    return FileResponse(p)


@app.get("/{path:path}", include_in_schema=False)
async def spa(path: str) -> Response:
    if path.startswith("api/") or path == "api" or path.startswith("runs/"):
        raise HTTPException(404, "not found")
    if not (DIST_DIR / "index.html").exists():
        return JSONResponse({"ok": True, "message": "Darwin Studio API — frontend not built (see /docs)"})
    if path:
        f = _safe_file(DIST_DIR, path)
        if f is not None:
            return FileResponse(f)
    return FileResponse(DIST_DIR / "index.html", media_type="text/html")
