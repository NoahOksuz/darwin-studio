"""RunManager — the one object app.py talks to. Use the module singleton: `from backend.runner import manager`.

Public API (all `async` unless noted; raise KeyError for unknown run/ad ids, ValueError for bad input):

    create_run(brief: Brief|dict|None = None, settings: BreederSettings|dict|None = None) -> Run   (created, not started)
    get(run_id) -> Run                         live Run, or rebuilt from runs/<id>/events.jsonl if not in memory
    list_runs() -> list[dict]                  [{id, status, created_at, product, brief: {product}, parent_run_id, recorded, generations, events}]
    start(run_id) -> None                      emits run_started and launches the evolution task (research
                                               phase -> research gate -> gen 0 ...)
    drop_finding(run_id, finding_id, reason="") -> None  research gate only (human_drop_finding); ConflictError otherwise
    approve_research(run_id, brief_patch=None, reason="") -> Brief   research gate only (human_approve_research);
                                               brief_patch may edit product, brand, audience_notes, brand_rules,
                                               banned_claims (idea/islands are immutable after start)
    wait_for_research_gate(run_id, timeout=30) -> bool   test/CLI helper (True = paused at the research gate)
    approve(run_id, reason="") -> bool         releases the human gate (emits human_approve); False if not waiting
    veto(run_id, ad_id, reason="") -> list[str]          vetoes ad + alive descendants (human_veto)
    rescue(run_id, ad_id, reason="") -> None             (human_rescue)
    lock_gene(run_id, gene, value: str|None, reason="")  (human_lock_gene; value None = unlock)
    set_settings(run_id, partial: dict, reason="") -> BreederSettings   (human_set_pressure)
    fork(run_id, generation, reason="") -> Run           new run: events copied up to gen's generation_committed,
                                                         run_forked, then a gate, then breeds generation+1 live
    start_finals(run_id) -> Finals             top-3 finalists, blind labels A/B/C, voting open, becomes the /vote run
    export_finals(run_id, fmt="text"|"csv") -> str       (finals_exported)
    import_brox(run_id, text) -> int           parsed brox reactions count (finals_imported, source manual)
    vote(label, voter_id) -> dict              {ok, votes} | {ok: False, error, votes?}; one vote per voter per run
    current_vote() -> dict                     {run_id, open, finalists: [{label, headline, script, image_url}]}
    finish(run_id, winner_id=None) -> str      winner id (run_finished)
    render(run_id, ad_ids=None) -> int         render key images now (asset_rendered + cost_update); returns count
    estimate_render(run_id, ad_ids=None) -> float
    lessons(island=None, limit=50) -> list[dict]  prior lessons across all runs (gene bank; event-log fallback)
    graph(scope="all", run_id=None, limit=400) -> dict    gene bank graph view (empty graph if unavailable)
    Cross-idea memory (v3): the evolution emits prior_lessons_loaded before research and lessons_learned after the
    final commit; if the finals start earlier, lessons are distilled in the background (and awaited by finish).
    genebank_query(name, cypher=None, run_id=None) -> dict  runs a gene bank query; logs genebank_query only into
                                               the given run_id (never a fallback run, never a finished run)
    ConflictError                              raised when an action does not fit the run's phase (HTTP 409):
                                               finished runs are immutable, gene locks wait while breeding,
                                               finals only at a gate / after evolution
    wait(run_id, timeout=None) -> None         await the evolution task (tests/CLI)
    health() -> dict                           {ok, llm, mock_llm, fal, mirofish, firecrawl, genebank}
    eventlog(run_id) -> EventLog               SYNC (also awaitable): the run's live log (subscribe(from_seq))
    genebank                                   property: the gene bank (GeneBank protocol)
    llm                                        property: the LLM adapter
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from typing import Any, Optional, Union

from backend.config import get_settings
from backend.eventlog import EventLog
from backend.evolution import ALIVE, Evolution
from backend.llm import LLM, get_llm
from backend.models import GENE_KEYS, Ad, AdStatus, BreederSettings, Brief, Finals, Reaction, Run

# Brief fields the human may edit at the research gate.
RESEARCH_EDITABLE = ("product", "brand", "audience_notes", "brand_rules", "banned_claims")
LIVE_STATUSES = ("researching", "awaiting_research_approval", "running", "awaiting_approval")
from backend.state import apply_event, replay

log = logging.getLogger("darwin.runner")


class ConflictError(Exception):
    """The action is valid but not in the run's current phase (HTTP 409)."""


def voter_hash(run_id: str, voter_id: str) -> str:
    return hashlib.sha256(f"{run_id}|{voter_id}".encode()).hexdigest()[:16]


class RunManager:
    def __init__(self, llm: Optional[LLM] = None, genebank: Any = None) -> None:
        self._llm = llm
        self._genebank = genebank
        self.runs: dict[str, Run] = {}
        self.logs: dict[str, EventLog] = {}
        self.evos: dict[str, Evolution] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.active_run_id: Optional[str] = None
        self.voters: dict[str, dict[str, str]] = {}
        self._aux_evos: dict[str, Evolution] = {}   # render helpers for runs without a live evolution
        self._orphans: set[str] = set()             # rebuilt runs waiting for an event loop to resume
        self._lesson_tasks: dict[str, asyncio.Task] = {}  # finals started before the final commit
        self._video_tasks: dict[str, asyncio.Task] = {}   # winner 20 s video ad (backend/render/video_ad.py)

    # ------------------------------------------------------------------ deps
    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = get_llm()
        if self._llm.cost_callback is None:
            self._llm.cost_callback = self._on_cost
        return self._llm

    @property
    def genebank(self) -> Any:
        if self._genebank is None:
            from backend.genebank import get_genebank

            self._genebank = get_genebank()
        return self._genebank

    def _on_cost(self, delta: float, item: str, context: Optional[dict]) -> None:
        rid = (context or {}).get("run_id")
        evo = self.evos.get(rid) if rid else None
        if evo is not None:
            evo.add_cost(delta, item)

    def health(self) -> dict:
        s = get_settings()
        name = getattr(self._genebank, "name", None) or ("memory" if s.genebank_mode == "memory" else s.genebank_mode)
        llm_name = "mock" if self.llm.is_mock else "anthropic"
        return {"ok": True, "llm": llm_name, "mock_llm": self.llm.is_mock, "fal": s.fal_key_present,
                "mirofish": bool(s.mirofish_url), "firecrawl": s.firecrawl_key_present, "genebank": name,
                "demo_pacing": s.demo_pacing, "research_provider": self.research_provider()}

    def research_provider(self) -> str:
        """What settings.research='auto' would pick right now (no network)."""
        try:
            from backend import research as rmod  # optional (another agent's module)

            for fn_name in ("pick_provider", "auto_provider", "resolve_provider"):
                fn = getattr(rmod, fn_name, None)
                if callable(fn):
                    try:
                        return str(fn("auto", self.llm))
                    except TypeError:
                        try:
                            return str(fn("auto"))
                        except Exception:
                            pass
                    except Exception:
                        pass
        except Exception:
            pass
        s = get_settings()
        if s.firecrawl_key_present and not self.llm.is_mock:
            return "firecrawl"
        if not self.llm.is_mock:
            return "claude_web_search"
        return "synthetic"

    # ------------------------------------------------------------------ internals
    def _attach(self, run: Run, elog: EventLog) -> None:
        elog.state_hooks.append(lambda ev: apply_event(run, ev))
        gb = self.genebank
        elog.hooks.append(gb.record_event)
        self.runs[run.id] = run
        self.logs[run.id] = elog

    def _ensure(self, run_id: str) -> Run:
        if run_id in self.runs:
            run = self.runs[run_id]
            if run_id in self._orphans:
                self._resume(run)
            return run
        elog = EventLog(run_id)
        if not elog.events:
            raise KeyError(f"unknown run {run_id}")
        run = replay(elog.events, run_id)
        self._attach(run, elog)
        # one-vote-per-voter survives a restart: vote_cast events carry a voter hash
        vs = self.voters.setdefault(run_id, {})
        for ev in elog.events:
            if ev.type == "vote_cast" and ev.data.get("voter"):
                vs[str(ev.data["voter"])] = str(ev.data.get("label") or "")
        if run.status in LIVE_STATUSES:
            self._orphans.add(run_id)
            self._resume(run)
        return run

    # ------------------------------------------------------------------ restart recovery
    def _resume_plan(self, run: Run) -> tuple[str, int]:
        """Where a run rebuilt from its log (no live task) stopped. Returns (kind, generation):
        gate | fork_gate | breed | complete | interrupted | pre_gen0 (researching / research gate / approved
        research but gen 0 not started: run_loop(start_generation=0) redoes only what is missing)."""
        events = self.logs[run.id].events
        committed = {int(e.data.get("generation", -1)) for e in events if e.type == "generation_committed"}
        last_c = max(committed, default=-1)
        for ev in reversed(events):
            t, d = ev.type, ev.data or {}
            if t == "log" and str(d.get("message", "")).startswith("Evolution complete"):
                return "complete", last_c
            if t == "awaiting_approval":
                g = int(d.get("generation", 0))
                return ("fork_gate" if g in committed else "gate"), g
            if t == "run_forked":
                return "fork_gate", int(d.get("from_generation", last_c))
            if t == "generation_committed":
                g = int(d.get("generation", 0))
                return ("breed" if g + 1 < run.brief.generations else "complete"), g + 1
            if t in ("generation_started", "human_approve", "gen_seeded", "ad_born"):
                return "interrupted", last_c
            if t == "run_started" or t.startswith("research_") or t in ("brief_derived", "human_drop_finding",
                                                                         "human_approve_research"):
                return "pre_gen0", 0
        return "interrupted", last_c

    def _resume(self, run: Run) -> None:
        """Re-attach an Evolution to a run that was paused or mid-flight when the server stopped."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # retried on the next _ensure from async code
        self._orphans.discard(run.id)
        if run.id in self.tasks or run.status not in LIVE_STATUSES:
            return
        kind, g = self._resume_plan(run)
        elog = self.logs[run.id]
        log.info("resuming %s after restart: %s %s", run.id, kind, g)
        if kind == "pre_gen0":
            where = ("the research gate" if run.status == "awaiting_research_approval" else
                     "generation 0" if run.research is not None and run.research.approved else "the research phase")
            elog.append_nowait("log", {"level": "info", "message": f"Server restarted — resumed at {where}."})
            self._launch(run, start_generation=0)
        elif kind == "gate":
            elog.append_nowait("log", {"level": "info", "message": f"Server restarted — resumed at the gate of generation {g}."})
            self._launch(run, start_generation=g, resume_at_gate=True)
        elif kind == "fork_gate":
            elog.append_nowait("log", {"level": "info", "message": f"Server restarted — resumed at the fork gate (generation {g})."})
            self._launch(run, start_generation=g + 1, fork_gate=g)
        elif kind == "breed":
            elog.append_nowait("log", {"level": "info", "message": f"Server restarted — resuming with generation {g}."})
            self._launch(run, start_generation=g)
        elif kind == "complete":
            return
        else:
            hint = (f"fork from generation {g} to continue" if g >= 0 else "start a new run")
            elog.append_nowait("log", {"level": "error", "fatal": True, "message": (
                f"Run interrupted by a server restart in the middle of a generation; {hint}.")})

    def _require_open(self, run: Run) -> None:
        """Recorded/finished runs are immutable (their log is the demo recording)."""
        if run.status == "finished":
            raise ConflictError("run is finished (recorded); fork it to change anything")

    def eventlog(self, run_id: str) -> EventLog:
        self._ensure(run_id)
        return self.logs[run_id]

    async def _emit(self, run_id: str, type: str, data: dict) -> Any:
        self._ensure(run_id)
        return await self.logs[run_id].append(type, data)

    def _ad(self, run: Run, ad_id: str) -> Ad:
        ad = run.ads.get(ad_id)
        if ad is None:
            raise KeyError(f"unknown ad {ad_id}")
        return ad

    # ------------------------------------------------------------------ lifecycle
    async def create_run(self, brief: Union[Brief, dict, None] = None,
                         settings: Union[BreederSettings, dict, None] = None) -> Run:
        b = brief if isinstance(brief, Brief) else Brief.model_validate(brief or {})
        if not (b.idea or "").strip():
            raise ValueError("idea is required (the only human input)")
        b.idea = b.idea.strip()
        st = settings if isinstance(settings, BreederSettings) else BreederSettings.model_validate(settings or {})
        run = Run(brief=b, settings=st)
        self._attach(run, EventLog(run.id, load_existing=False))
        return run

    async def get(self, run_id: str) -> Run:
        return self._ensure(run_id)

    async def list_runs(self) -> list[dict]:
        ids = list(dict.fromkeys(list(self.runs.keys()) + EventLog.list_runs()))
        out = []
        for rid in ids:
            try:
                run = self._ensure(rid)
            except Exception:
                continue
            elog = self.logs.get(rid)
            out.append({"id": run.id, "status": run.status, "created_at": run.created_at,
                        "idea": run.brief.idea, "product": run.brief.product, "brief": {"product": run.brief.product},
                        "parent_run_id": run.parent_run_id, "recorded": bool(elog and elog.path.exists()),
                        "generations": len(run.generations), "events": len(elog.events) if elog else 0})
        out.sort(key=lambda r: -r["created_at"])
        return out

    def _launch(self, run: Run, **kw: Any) -> None:
        old = self._aux_evos.pop(run.id, None)
        if old is not None:
            self._drop_hook(run.id, old)
        evo = Evolution(run, self.logs[run.id], self.llm, self.genebank)
        self.evos[run.id] = evo
        task = asyncio.create_task(evo.run_loop(**kw), name=f"evolution-{run.id}")
        self.tasks[run.id] = task
        rid = run.id

        def _done(t: asyncio.Task) -> None:
            if not t.cancelled() and t.exception() is None:
                asyncio.ensure_future(self._auto_finish(rid))

        task.add_done_callback(_done)

    async def _auto_finish(self, run_id: str) -> None:
        """settings.auto_finish: evolution complete -> finals -> finish (best fitness) -> scripts -> voice -> video."""
        try:
            run = self._ensure(run_id)
            if not getattr(run.settings, "auto_finish", False) or run.status in ("finished", "error"):
                return
            if not any(e.type == "lessons_learned" for e in self.logs[run_id].events):
                return  # stopped / paused / failed, not a completed evolution
            await self._emit(run_id, "log", {"level": "info", "message":
                             "Auto: evolution complete — finals, winner by crowd + Jev, then scripts, voice and video "
                             "(settings.auto_finish)"})
            if not run.finals.finalist_ids:
                await self.start_finals(run_id)
            await self.finish(run_id)
        except Exception as e:  # noqa: BLE001 - never crash the loop; the human can still finish by hand
            log.warning("auto finish failed for %s: %s", run_id, e)

    async def start(self, run_id: str) -> None:
        run = self._ensure(run_id)
        if run_id in self.tasks or run.status != "created":
            return
        await self._emit(run_id, "run_started", {"run": run.model_dump(mode="json", exclude={"ads"})})
        self._launch(run)

    async def wait(self, run_id: str, timeout: Optional[float] = None) -> None:
        t = self.tasks.get(run_id)
        if t is not None:
            await asyncio.wait_for(asyncio.shield(t), timeout=timeout)

    async def wait_for_gate(self, run_id: str, timeout: float = 30.0) -> Optional[int]:
        """Test/CLI helper: wait until the run is paused at the human gate (or finished)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            evo = self.evos.get(run_id)
            if evo is not None and evo.waiting_gate is not None:
                return evo.waiting_gate
            if evo is not None and evo.done:
                return None
            await asyncio.sleep(0.01)
        raise TimeoutError("gate not reached")

    async def wait_for_research_gate(self, run_id: str, timeout: float = 30.0) -> bool:
        """Test/CLI helper: wait until the run is paused at the research gate (True) or past it (False)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            evo = self.evos.get(run_id)
            if evo is not None and evo.waiting_research:
                return True
            if evo is not None and (evo.done or evo.waiting_gate is not None):
                return False
            await asyncio.sleep(0.01)
        raise TimeoutError("research gate not reached")

    def _drop_hook(self, run_id: str, evo: Evolution) -> None:
        try:
            self.logs[run_id].state_hooks.remove(evo._track)
        except (KeyError, ValueError):
            pass

    def _stop_evolution(self, run_id: str) -> None:
        t = self.tasks.get(run_id)
        if t is not None and not t.done():
            t.cancel()

    # ------------------------------------------------------------------ breeder actions
    async def approve(self, run_id: str, reason: str = "") -> bool:
        self._ensure(run_id)
        evo = self.evos.get(run_id)
        if evo is not None and evo.waiting_research:  # generic "approve" at the research gate = approve as derived
            await self.approve_research(run_id, None, reason)
            return True
        if evo is None or evo.waiting_gate is None:
            return False
        g = evo.waiting_gate
        evo.waiting_gate = None  # released now (prevents double approvals / stale gate reads)
        await self._emit(run_id, "human_approve", {"generation": g, "reason": reason or "approved"})
        evo.gate.set()
        return True

    def _research_gate(self, run_id: str) -> tuple[Run, Evolution]:
        run = self._ensure(run_id)
        self._require_open(run)
        evo = self.evos.get(run_id)
        if evo is None or not evo.waiting_research or run.research is None:
            raise ConflictError("run is not waiting at the research gate")
        return run, evo

    async def drop_finding(self, run_id: str, finding_id: str, reason: str = "") -> None:
        run, _evo = self._research_gate(run_id)
        f = next((x for x in run.research.findings if x.id == finding_id), None)  # type: ignore[union-attr]
        if f is None:
            raise KeyError(f"unknown finding {finding_id}")
        if f.dropped:
            return
        await self._emit(run_id, "human_drop_finding", {"finding_id": finding_id, "reason": reason or "dropped"})

    async def approve_research(self, run_id: str, brief_patch: Optional[dict] = None, reason: str = "") -> Brief:
        run, evo = self._research_gate(run_id)
        patch = dict(brief_patch or {})
        bad = [k for k in patch if k not in RESEARCH_EDITABLE and patch[k] != getattr(run.brief, k, None)]
        if bad:
            raise ValueError(f"brief fields {bad} cannot be edited at the research gate; editable: "
                             f"{list(RESEARCH_EDITABLE)}")
        edits = {k: v for k, v in patch.items() if k in RESEARCH_EDITABLE}
        for k in ("brand_rules", "banned_claims"):
            if k in edits:
                v = edits[k]
                if isinstance(v, str):
                    v = [x for x in v.split("\n")]
                edits[k] = [str(x).strip() for x in (v or []) if str(x).strip()]
        for k in ("product", "brand", "audience_notes"):
            if k in edits:
                edits[k] = str(edits[k] or "").strip()
                if not edits[k] and k != "audience_notes":
                    raise ValueError(f"{k} cannot be empty")
        brief = Brief.model_validate({**run.brief.model_dump(), **edits})
        evo.waiting_research = False  # released now (no double approvals)
        await self._emit(run_id, "human_approve_research", {"brief": brief.model_dump(mode="json"),
                                                            "reason": reason or "approved",
                                                            "edited": sorted(edits)})
        evo.research_gate.set()
        return run.brief

    def lineage(self, run: Run, ad_id: str) -> list[str]:
        root = self._ad(run, ad_id)
        ids = [root.id] if root.status != AdStatus.dead else []
        frontier = {root.id}
        seen = {root.id}
        while frontier:
            kids = [a for a in run.ads.values() if a.id not in seen and any(p in frontier for p in a.parents)]
            frontier = set()
            for k in sorted(kids, key=lambda a: (a.generation, a.id)):
                seen.add(k.id)
                frontier.add(k.id)
                if k.status in ALIVE:
                    ids.append(k.id)
        return ids

    async def veto(self, run_id: str, ad_id: str, reason: str = "") -> list[str]:
        run = self._ensure(run_id)
        self._require_open(run)
        ids = self.lineage(run, ad_id)
        if not ids:
            raise ConflictError("ad is already dead and has no living descendants; nothing to veto")
        # Children still being bred from this lineage are vetoed at birth by Evolution._breed_island.
        await self._emit(run_id, "human_veto", {"ad_id": ad_id, "lineage_ad_ids": ids, "reason": reason or "vetoed"})
        return ids

    async def rescue(self, run_id: str, ad_id: str, reason: str = "") -> None:
        run = self._ensure(run_id)
        self._require_open(run)
        self._ad(run, ad_id)
        await self._emit(run_id, "human_rescue", {"ad_id": ad_id, "reason": reason or "rescued"})

    async def lock_gene(self, run_id: str, gene: str, value: Optional[str], reason: str = "") -> None:
        run = self._ensure(run_id)
        self._require_open(run)
        if gene not in GENE_KEYS:
            raise ValueError(f"unknown gene {gene!r}; expected one of {GENE_KEYS}")
        if value is not None and not str(value).strip():
            value = None  # "" = unlock (never force a gene to an empty string)
        evo = self.evos.get(run_id)
        if evo is not None and evo.breeding:
            raise ConflictError("children are being bred right now; lock genes at the gate")
        await self._emit(run_id, "human_lock_gene", {"gene": gene, "value": value, "reason": reason or ""})

    async def set_settings(self, run_id: str, partial: dict, reason: str = "") -> BreederSettings:
        run = self._ensure(run_id)
        self._require_open(run)
        cur = run.settings.model_dump()
        partial = {k: v for k, v in (partial or {}).items() if k in BreederSettings.model_fields}
        new = BreederSettings.model_validate({**cur, **partial})
        if "selection_pressure" in partial:
            new.selection_pressure = max(0.0, min(1.0, new.selection_pressure))
        if "jev_weight" in partial:
            new.jev_weight = max(0.0, min(1.0, new.jev_weight))
        changed = {k: v for k, v in new.model_dump().items() if cur.get(k) != v}
        await self._emit(run_id, "human_set_pressure", {"settings": new.model_dump(mode="json"), "changed": changed,
                                                         "reason": reason or ""})
        evo = self.evos.get(run_id)
        if new.auto_approve and evo is not None and evo.waiting_gate is not None:
            await self.approve(run_id, reason or "auto-approve switched on")
        if new.auto_approve_research and evo is not None and evo.waiting_research:
            await self.approve_research(run_id, None, reason or "auto-approve research switched on")
        return run.settings

    # ------------------------------------------------------------------ fork / rollback
    async def fork(self, run_id: str, generation: int, reason: str = "") -> Run:
        parent = self._ensure(run_id)
        pevents = self.logs[run_id].events
        idx = None
        for i, ev in enumerate(pevents):
            if ev.type == "generation_committed" and int(ev.data.get("generation", -1)) == int(generation):
                idx = i
        if idx is None:
            raise ValueError(f"generation {generation} of {run_id} was never committed")
        child = Run(brief=parent.brief.model_copy(deep=True), settings=parent.settings.model_copy(deep=True))
        new_id = child.id
        elog = EventLog(new_id, load_existing=False)
        self._attach(child, elog)
        for ev in pevents[: idx + 1]:
            data = json.loads(json.dumps(ev.data))
            if ev.type == "run_started":
                r = data.get("run") or {}
                r["id"] = new_id
                r["parent_run_id"] = run_id
                r["forked_from_generation"] = int(generation)
                b = r.get("brief") or {}
                b["generations"] = max(int(b.get("generations", 0)), int(generation) + 2)
                r["brief"] = b
                data["run"] = r
            elif ev.type == "ad_born":
                data["ad"]["run_id"] = new_id
            await elog.append(ev.type, data, external_hooks=False, ts=ev.ts)
        # rescue/veto/lock events made *after* the commit are not copied: the fork starts clean.
        branch = None
        try:
            branch = await self.genebank.fork(run_id, int(generation), new_id)
        except Exception as e:
            log.warning("gene bank fork failed: %s", e)
        await elog.append("run_forked", {"parent_run_id": run_id, "from_generation": int(generation),
                                         "reason": reason or "rollback", "branch": branch})
        self._launch(child, start_generation=int(generation) + 1, fork_gate=int(generation))
        return child

    # ------------------------------------------------------------------ finals
    async def start_finals(self, run_id: str) -> Finals:
        run = self._ensure(run_id)
        self._require_open(run)
        if run.finals.finalist_ids:
            raise ConflictError("finals already started")
        evo = self.evos.get(run_id)
        t = self.tasks.get(run_id)
        if evo is not None and t is not None and not t.done() and (evo.waiting_gate is None or run.research is not None
                                                                     and not run.research.approved):
            raise ConflictError("a generation is being bred/screened/judged; start the finals at the gate "
                                "or when evolution is complete")
        self._stop_evolution(run_id)
        gens = sorted({a.generation for a in run.ads.values()}, reverse=True)
        cands: list[Ad] = []
        for g in gens:
            # only screened + judged ads (an alive ad without crowd fitness never met the predators)
            cands += sorted([a for a in run.ads.values() if a.generation == g and a.status in ALIVE
                             and any(k in a.fitness for k in ("mirofish", "local_crowd"))],
                            key=lambda a: -a.primary_fitness)
            if len(cands) >= 3:
                break
        # dedupe identical concepts (elite copies / migrants share a genome)
        uniq: list[Ad] = []
        seen_g: set[str] = set()
        for a in cands:
            key = a.genome.model_dump_json()
            if key not in seen_g:
                seen_g.add(key)
                uniq.append(a)
        chosen: list[Ad] = []
        for a in uniq:  # best per island first
            if a.island not in {c.island for c in chosen} and len(chosen) < 3:
                chosen.append(a)
        for a in uniq:
            if len(chosen) >= 3:
                break
            if a not in chosen:
                chosen.append(a)
        chosen.sort(key=lambda a: -a.primary_fitness)
        letters = ["A", "B", "C"][: len(chosen)]
        shuffled = [a.id for a in chosen]
        random.Random(run_id).shuffle(shuffled)
        finals = Finals(finalist_ids=[a.id for a in chosen], labels=dict(zip(letters, shuffled)),
                        votes={l: 0 for l in letters}, voting_open=True)
        await self._emit(run_id, "finals_started", {"finals": finals.model_dump(mode="json")})
        self.active_run_id = run_id
        self.voters[run_id] = {}
        if not self._has_lessons(run_id) and run_id not in self._lesson_tasks:
            self._lesson_tasks[run_id] = asyncio.create_task(self._learn(run_id), name=f"lessons-{run_id}")
        return run.finals

    # ------------------------------------------------------------------ cross-idea memory (v3)
    def _has_lessons(self, run_id: str) -> bool:
        return any(ev.type == "lessons_learned" for ev in self.logs[run_id].events)

    async def _learn(self, run_id: str) -> None:
        """Distil lessons for a run whose evolution stopped before its final commit (never raises)."""
        try:
            from backend.lessons import learn

            run = self._ensure(run_id)
            if self._has_lessons(run_id) or run.status == "finished":
                return

            async def emit(t: str, data: dict) -> Any:
                return await self.logs[run_id].append(t, data)

            await learn(run, self.llm, self.genebank, list(self.logs[run_id].events), emit)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("lesson distillation failed for %s: %s", run_id, e)

    async def lessons(self, island: Optional[str] = None, limit: int = 50) -> list[dict]:
        from backend.lessons import _to_lesson, gb_call, lessons_from_logs

        limit = max(1, min(int(limit or 50), 200))
        islands = [island] if island else []
        ok, res = await gb_call(self.genebank, "prior_lessons", islands, "", None, limit)
        if ok:
            ls = [l for l in (_to_lesson(x) for x in (res or [])) if l is not None]
            if island:
                ls = [l for l in ls if l.island in (island, None)]
            ls = ls[:limit]
        else:  # gene bank method missing/failing: lessons straight from the recorded event logs
            ls = await asyncio.to_thread(lessons_from_logs, islands, "", None, limit)
        return [l.model_dump(mode="json") for l in ls]

    async def graph(self, scope: str = "all", run_id: Optional[str] = None, limit: int = 400) -> dict:
        from backend.lessons import gb_call

        empty = {"nodes": [], "edges": [], "cypher": "", "ms": 0, "backend": "none", "counts": {}}
        scope = scope if scope in ("all", "idea", "run") else "all"
        limit = max(1, min(int(limit or 400), 2000))
        ok, res = await gb_call(self.genebank, "graph", scope, run_id=run_id, limit=limit, timeout=30.0)
        if not ok or not isinstance(res, dict):
            return empty
        return {**empty, **res}

    def _builtin_export(self, run: Run, fmt: str) -> str:
        rows = []
        for label, aid in sorted(run.finals.labels.items()):
            a = run.ads.get(aid)
            if a:
                rows.append((label, a))
        if fmt == "csv":
            lines = ["label,concept_id,headline,script"]
            for label, a in rows:
                esc = lambda s: '"' + s.replace('"', '""') + '"'  # noqa: E731
                lines.append(",".join([label, a.id, esc(a.headline), esc(a.script)]))
            return "\n".join(lines)
        out = [f"Ad concepts for {run.brief.brand} — {run.brief.product}", ""]
        for label, a in rows:
            out += [f"Concept {label} [{a.id}]", f"Headline: {a.headline}", f"Script: {a.script}", ""]
        return "\n".join(out)

    async def export_finals(self, run_id: str, fmt: str = "text") -> str:
        run = self._ensure(run_id)
        fmt = "csv" if fmt == "csv" else "text"
        text = None
        try:
            from backend.judges.brox import export_finalists  # lazy, optional

            text = export_finalists(run, fmt)
        except Exception as e:
            log.info("brox export unavailable (%s); using built-in export", e)
        if not text:
            text = self._builtin_export(run, fmt)
        if run.status != "finished":  # never append to a finished recording
            await self._emit(run_id, "finals_exported", {"text": text, "format": fmt})
        return text

    async def import_brox(self, run_id: str, text: str) -> int:
        run = self._ensure(run_id)
        self._require_open(run)
        from backend.judges.brox import parse_import  # raises ImportError if the module is missing

        res = parse_import(text, run)
        warnings: list[str] = []
        if isinstance(res, tuple):
            reactions, warnings = res[0], list(res[1] or [])
        else:
            reactions = res
        reactions = [r if isinstance(r, Reaction) else Reaction.model_validate(r) for r in (reactions or [])]
        await self._emit(run_id, "finals_imported", {"reactions": [r.model_dump(mode="json") for r in reactions],
                                                     "source": "manual", "warnings": warnings})
        return len(reactions)

    async def _vote_run_id(self) -> Optional[str]:
        """Run whose finals the room votes on: the one finals were last started on, or (after a server
        restart) the most recent recorded run that still has voting open."""
        if self.active_run_id:
            return self.active_run_id
        try:
            for r in await self.list_runs():
                if r.get("status") == "finals" and self._ensure(r["id"]).finals.voting_open:
                    self.active_run_id = r["id"]
                    return r["id"]
        except Exception as e:  # never break the vote page
            log.warning("vote run lookup failed: %s", e)
        return None

    async def vote(self, label: str, voter_id: str) -> dict:
        rid = await self._vote_run_id()
        if not rid:
            return {"ok": False, "error": "no active vote"}
        run = self._ensure(rid)
        label = (label or "").strip().upper()
        if not run.finals.voting_open:
            return {"ok": False, "error": "voting closed", "votes": dict(run.finals.votes)}
        if label not in run.finals.labels:
            return {"ok": False, "error": f"unknown label {label}", "votes": dict(run.finals.votes)}
        voters = self.voters.setdefault(rid, {})
        vid = str(voter_id or "")
        if not vid:
            return {"ok": False, "error": "voter_id required", "votes": dict(run.finals.votes)}
        vh = voter_hash(rid, vid)
        if vh in voters:
            return {"ok": False, "error": "already voted", "duplicate": True, "label": voters[vh],
                    "votes": dict(run.finals.votes)}
        voters[vh] = label
        votes = dict(run.finals.votes)
        votes[label] = votes.get(label, 0) + 1
        await self._emit(rid, "vote_cast", {"label": label, "votes": votes, "voter": vh})
        return {"ok": True, "votes": dict(run.finals.votes)}

    async def current_vote(self) -> dict:
        rid = await self._vote_run_id()
        if not rid:
            return {"run_id": None, "open": False, "finalists": []}
        run = self._ensure(rid)
        fin = []
        for label, aid in sorted(run.finals.labels.items()):
            a = run.ads.get(aid)
            if a is None:
                continue
            img = next((x.url for x in a.assets if x.kind == "image"), None)
            fin.append({"label": label, "headline": a.headline, "script": a.script, "image_url": img})
        return {"run_id": rid, "open": run.finals.voting_open, "finalists": fin}

    async def finish(self, run_id: str, winner_id: Optional[str] = None) -> str:
        run = self._ensure(run_id)
        self._require_open(run)
        self._stop_evolution(run_id)
        t = self.tasks.get(run_id)
        if t is not None and not t.done():
            try:  # let the cancelled loop flush its pending LLM cost before the totals are read
                await asyncio.wait_for(asyncio.shield(t), timeout=2)
            except BaseException:
                pass
        # cross-idea memory: every finished run leaves lessons behind (distilled now if evolution stopped early)
        lt = self._lesson_tasks.pop(run_id, None)
        if lt is not None and not lt.done():
            try:
                await asyncio.wait_for(asyncio.shield(lt), timeout=90)
            except BaseException:
                pass
        if not self._has_lessons(run_id) and any(a.fitness for a in run.ads.values()):
            try:
                await asyncio.wait_for(self._learn(run_id), timeout=90)
            except Exception as e:  # never block the finish
                log.warning("lessons at finish failed: %s", e)
        fin = run.finals
        how = "breeder"
        if winner_id and winner_id not in run.ads:
            raise KeyError(f"unknown ad {winner_id}")
        if not winner_id and fin.votes and max(fin.votes.values(), default=0) > 0:
            best = max(fin.votes.values())
            labels = [l for l, n in fin.votes.items() if n == best]
            ids = [fin.labels[l] for l in labels if l in fin.labels]
            if ids:
                winner_id = max(ids, key=lambda i: run.ads[i].primary_fitness)
                how = "room vote"
        if not winner_id:
            pool = [run.ads[i] for i in fin.finalist_ids if i in run.ads] or \
                   [a for a in run.ads.values() if a.status in ALIVE]
            if pool:
                winner_id = max(pool, key=lambda a: a.primary_fitness).id
                how = "best crowd score"
        winner_id = winner_id or ""
        elog = self.logs[run_id]
        opinions = 0
        for ev in elog.events:
            if ev.type == "ad_scored":
                opinions += 1 + int((ev.data.get("reaction") or {}).get("metrics", {}).get("panel_size", 0) or 0)
            elif ev.type == "finals_imported":
                opinions += len(ev.data.get("reactions") or [])
        opinions += sum(fin.votes.values())
        t0 = elog.events[0].ts if elog.events else time.time()
        stats = {"ads_bred": len(run.ads), "opinions": opinions,
                 "generations": len([g for g in run.generations if g.ad_ids]),
                 "minutes": round((time.time() - t0) / 60, 1), "cost_usd": round(run.cost_usd_total, 4)}
        await self._emit(run_id, "run_finished", {"winner_id": winner_id, "stats": stats, "decided_by": how})
        if winner_id:
            try:
                from backend.render.fal_render import fal_available
                from backend.render.video_ad import winner_video_enabled

                if fal_available() and winner_video_enabled():
                    self.start_winner_chain(run_id, winner_id)
            except Exception as e:  # never block the finish
                log.warning("winner video not started: %s", e)
        return winner_id

    # ------------------------------------------------------------------ winner 20 s video ad
    def winner_id(self, run_id: str) -> Optional[str]:
        self._ensure(run_id)
        for ev in reversed(self.logs[run_id].events):
            if ev.type == "run_finished":
                return ev.data.get("winner_id") or None
        return None

    def winner_video_running(self, run_id: str) -> bool:
        t = self._video_tasks.get(run_id)
        return t is not None and not t.done()

    def start_winner_chain(self, run_id: str, ad_id: str) -> bool:
        """Finish -> 10 scripts (twins + Jev pick one, ElevenLabs voice) -> 20 s video from the chosen script.
        If the scripts step fails, the video is still made from its own storyboard."""
        if self.winner_video_running(run_id):
            return False

        async def chain() -> None:
            from backend import scripts_gen

            run = self._ensure(run_id)
            run_dir = get_settings().runs_dir / run_id

            async def emit(t: str, data: dict) -> Any:
                return await self._emit(run_id, t, data)

            entry = (getattr(run, "scripts", None) or {}).get(ad_id)
            if entry is None or not entry.selected:
                try:
                    await scripts_gen.run_pipeline(run, self.llm, emit, run_dir, ad_id=ad_id,
                                                   events=list(self.logs[run_id].events))
                except Exception as e:  # noqa: BLE001 - fall back to the storyboard video
                    log.warning("winner scripts failed for %s: %s", run_id, e)
            await self._winner_video(run_id, ad_id)

        self._video_tasks[run_id] = asyncio.create_task(chain(), name=f"winner-chain-{run_id}")
        return True

    def start_winner_video(self, run_id: str, ad_id: str, force: bool = False, use_script: bool = True) -> bool:
        """Launch the 20 s ad render in the background (False if one is already running for this run).
        use_script: build it from the ad's SELECTED script (CONTRACT §13) when there is one."""
        if self.winner_video_running(run_id):
            return False
        self._video_tasks[run_id] = asyncio.create_task(self._winner_video(run_id, ad_id, force, use_script),
                                                        name=f"winner-video-{run_id}")
        return True

    def selected_script(self, run_id: str, ad_id: str) -> Optional[tuple[Any, Any, Any, Optional[str]]]:
        """(VideoScript, VoiceChoice|None, voice-over Asset|None, selected_by) of the ad's selected script, or None."""
        run = self._ensure(run_id)
        entry = (getattr(run, "scripts", None) or {}).get(ad_id)
        if entry is None or not entry.selected:
            return None
        script = next((s for s in entry.scripts if s.id == entry.selected), None)
        if script is None:
            return None
        return script, entry.voice.get(script.id), entry.voiceovers.get(script.id), entry.selected_by

    async def _winner_video(self, run_id: str, ad_id: str, force: bool = False, use_script: bool = True) -> Optional[Any]:
        from backend.render.video_ad import render_winner_ad

        run = self._ensure(run_id)
        ad = self._ad(run, ad_id)
        run_dir = get_settings().runs_dir / run_id

        async def emit(t: str, data: dict) -> Any:
            return await self._emit(run_id, t, data)

        sel = self.selected_script(run_id, ad_id) if use_script else None
        kw: dict = {}
        if sel is not None:
            kw = {"script": sel[0], "voice": sel[1], "voiceover": sel[2], "selected_by": sel[3]}
        try:
            asset = await render_winner_ad(ad, run.brief, run_dir, self.llm, emit=emit, force=force, **kw)
        except Exception as e:
            log.warning("winner video failed for %s: %s", run_id, e)
            await self._emit(run_id, "log", {"level": "warn", "winner_video": {"step": "failed"},
                                             "message": f"Winner video: failed — {type(e).__name__}: {str(e)[:200]}"})
            return None
        # record each video once (a forced re-render replaces it); its spend is counted with that record
        prev = [a for a in ad.assets if a.kind == "video" and a.url == asset.url]
        if prev and not force:
            return asset
        ev = {"ad_id": ad_id, "asset": asset.model_dump(mode="json")}
        if sel is not None:
            ev["script_id"] = sel[0].id
        await self._emit(run_id, "asset_rendered", ev)
        if asset.cost_usd > 0:
            total = round(run.cost_usd_total + asset.cost_usd, 6)
            await self._emit(run_id, "cost_update", {"delta_usd": asset.cost_usd, "total_usd": total,
                                                     "item": f"winner video {ad_id} ({asset.model})", "category": "render"})
        return asset

    # ------------------------------------------------------------------ extras
    async def render(self, run_id: str, ad_ids: Optional[list[str]] = None) -> int:
        run = self._ensure(run_id)
        self._require_open(run)
        evo = self.evos.get(run_id) or self._aux_evos.get(run_id)
        if evo is None:  # one helper per run (Evolution registers a state hook; never create one per click)
            evo = self._aux_evos[run_id] = Evolution(run, self.logs[run_id], self.llm, self.genebank)
        if ad_ids is not None:
            ad_ids = list(dict.fromkeys(ad_ids))  # duplicates would render (and bill) twice
        if ad_ids is None:
            ad_ids = list(run.finals.finalist_ids) or [
                a.id for a in run.ads.values() if a.generation == run.current_generation and a.status in ALIVE]
        return await evo.render_elites(run.current_generation, ad_ids)

    async def estimate_render(self, run_id: str, ad_ids: Optional[list[str]] = None) -> float:
        run = self._ensure(run_id)
        n = len(ad_ids) if ad_ids is not None else len(run.finals.finalist_ids or [])
        try:
            from backend.render.fal_render import estimate_render_cost

            return float(estimate_render_cost(n))
        except Exception:
            return 0.0

    async def genebank_query(self, name: str, cypher: Optional[str] = None, run_id: Optional[str] = None) -> dict:
        res = await self.genebank.query(name, cypher)
        # Recorded only in the run the caller is looking at (never a fallback run), and never into a
        # finished recording.
        target = None
        if run_id:
            try:
                target = self._ensure(run_id)
            except KeyError:
                target = None
        if target is not None and target.status != "finished":
            rid = target.id
            await self._emit(rid, "genebank_query", {"name": name, "cypher": res.get("cypher"),
                                                     "rows": (res.get("rows") or [])[:50], "ms": res.get("ms")})
        return res


manager = RunManager()


def get_manager() -> RunManager:
    return manager
