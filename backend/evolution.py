"""The evolution loop (CONTRACT §3) for one run.

Rule: Evolution never mutates `run` directly. It reads state, decides, and emits events; the state
reducer (backend/state.py, attached as an EventLog state hook) updates the Run. Hence the live Run and
a replay of events.jsonl are always identical.

    evo = Evolution(run, eventlog, llm, genebank)
    await evo.run_loop()                                     # fresh run: seed gen 0 ... last gen
    await evo.run_loop(start_generation=g+1, fork_gate=g)    # forked run: gate, then breed g+1 ...

v2: a fresh run (start_generation=0) first runs the RESEARCH phase (backend/research.py: run_research, imported
lazily; an in-engine synthetic dossier is used if it is missing or fails), commits it to the gene bank, waits at
the RESEARCH GATE (unless settings.auto_approve_research), then seeds gen 0 from the research context. A run that
already has a completed research phase in its log (forks, restarts) never researches again.

v3 (cross-idea memory, backend/lessons.py): a fresh run first emits prior_lessons_loaded (lessons from OTHER runs +
cross-idea gene stats, from the gene bank; never blocks), feeds them to research synthesis and gen-0 seeding, and
after the FINAL generation is committed distils this run's lessons (lessons_learned; gene bank commit_lessons).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import random
import time
from typing import Any, Optional

from backend.config import get_settings
from backend.eventlog import EventLog
from backend.crowd import assemble_crowd
from backend.judges.local_crowd import LocalCrowd
from backend.lessons import learn, load_prior
from backend.llm import LLM
from backend.judges import jev as jev_judge
from backend.models import (SOURCE_LABELS, Ad, AdStatus, Brief, Finding, IslandProfile, Reaction,
                            ResearchDossier, Run, crowd_fitness, ensemble_fitness)
from backend.llm import REWRITE_SCHEMA
from backend.genebank.base import restrict_priors, same_idea
from backend.operators import REWRITE_SYSTEM, fix_headline_bleed, make_child, norm_headline, select, tournament_size
from backend.predators import MOCK_FALLBACK_TAG, screen
from backend.seeding import island_findings, make_ad, seed_generation

log = logging.getLogger("darwin.evolution")

PACED = {"ad_born", "ad_killed", "ad_scored", "feed_post", "ad_culled", "jev_scored"}
JEV_FEASIBILITY_TIMEOUT_S = 180.0
JEV_SCORE_TIMEOUT_S = 300.0
ALIVE = (AdStatus.alive, AdStatus.rescued)


class Evolution:
    def __init__(self, run: Run, eventlog: EventLog, llm: LLM, genebank: Any) -> None:
        self.run = run
        self.log = eventlog
        self.llm = llm
        self.genebank = genebank
        self.settings = get_settings()
        self.gate = asyncio.Event()
        self.waiting_gate: Optional[int] = None
        self.research_gate = asyncio.Event()
        self.waiting_research = False      # True while paused at the research gate (before gen 0)
        self.researching = False
        self.reactions: dict[str, dict] = {}
        self.jev: dict[str, dict] = {}       # ad_id -> jev_scored data (Jev's verdict per ad)
        self.local_crowd = LocalCrowd(llm, run.id, self.settings.runs_dir)
        self._foreign_heads: Optional[set[str]] = None  # headlines bred for other ideas (idea-bleed guard)
        self._mirofish: Any = None
        self._pending_cost = 0.0
        self._pending_item = ""
        self._gen_t0: dict[int, float] = {}
        self.done = False
        self.breeding = False  # True while children are being made (gene locks would race; see runner)
        self._fallbacks_seen = int(getattr(llm, "fallback_count", 0) or 0)
        for ev in self.log.events:
            self._track(ev)
        self.log.state_hooks.append(self._track)

    # ------------------------------------------------------------------ plumbing
    def _track(self, ev: Any) -> None:
        if ev.type == "ad_scored":
            self.reactions[ev.data.get("ad_id")] = ev.data.get("reaction") or {}
        elif ev.type == "jev_scored":
            self.jev[ev.data.get("ad_id")] = ev.data

    async def emit(self, type: str, data: dict) -> Any:
        ev = await self.log.append(type, data)
        pacing = self.settings.demo_pacing
        if pacing > 0 and type in PACED:
            await asyncio.sleep(pacing)
        return ev

    def add_cost(self, delta: float, item: str) -> None:
        self._pending_cost += delta
        self._pending_item = item

    async def _report_fallbacks(self, phase: str) -> None:
        n = int(getattr(self.llm, "fallback_count", 0) or 0)
        if n > self._fallbacks_seen:
            k, self._fallbacks_seen = n - self._fallbacks_seen, n
            await self.emit("log", {"level": "warn", "message": (
                f"{k} LLM call(s) failed during {phase}; offline mock output was used instead "
                "(those ads/verdicts are not Claude output)."), "mock_fallback": k})

    def flush_cost_nowait(self) -> None:
        """Synchronous flush (used when the task is cancelled mid-phase: spend already billed)."""
        if self._pending_cost <= 0:
            return
        delta, self._pending_cost = self._pending_cost, 0.0
        total = round(self.run.cost_usd_total + delta, 6)
        try:
            self.log.append_nowait("cost_update", {"delta_usd": round(delta, 6), "total_usd": total,
                                                   "item": self._pending_item or "llm (interrupted phase)",
                                                   "category": "llm"})
        except Exception as e:  # pragma: no cover
            log.warning("cost flush on cancel failed: %s", e)

    async def flush_cost(self, item: Optional[str] = None, category: str = "llm") -> None:
        try:
            await self._report_fallbacks(item or "this phase")
        except Exception:  # pragma: no cover
            pass
        if self._pending_cost <= 0:
            return
        delta, self._pending_cost = self._pending_cost, 0.0
        total = round(self.run.cost_usd_total + delta, 6)
        await self.emit("cost_update", {"delta_usd": round(delta, 6), "total_usd": total,
                                        "item": item or self._pending_item, "category": category})
        cap = float(getattr(self.settings, "llm_budget_usd", 0.0) or 0.0)
        if cap > 0 and total > cap:
            raise RuntimeError(f"LLM spend cap reached: ${total:.2f} > LLM_BUDGET_USD=${cap:.2f} "
                               "(raise it, then fork from the last committed generation)")

    def ads_of(self, generation: int, island: Optional[str] = None, statuses=None) -> list[Ad]:
        out = [a for a in self.run.ads.values() if a.generation == generation and (island is None or a.island == island)]
        if statuses is not None:
            out = [a for a in out if a.status in statuses]
        return out

    def _rng(self, *parts: Any) -> random.Random:
        return random.Random("|".join(str(p) for p in (self.run.id, *parts)))

    def _last_selection(self, generation: int, island: str) -> Optional[dict]:
        for ev in reversed(self.log.events):
            if ev.type == "selection_done" and ev.data.get("generation") == generation and ev.data.get("island") == island:
                return ev.data
        return None

    # ------------------------------------------------------------------ main loop
    async def run_loop(self, start_generation: int = 0, fork_gate: Optional[int] = None,
                       resume_at_gate: bool = False) -> None:
        """resume_at_gate=True: the run was rebuilt from its log while paused at the human gate of
        `start_generation` (server restart) — re-await that gate, then continue normally.
        start_generation=0 also covers a restart during research / at the research gate."""
        try:
            if resume_at_gate:
                pass
            elif start_generation == 0:
                if not self._has("prior_lessons_loaded"):
                    await self.load_prior_lessons()
                if self.run.research is None or not self.research_complete():
                    await self.research()
                if self.run.research is None or not self.run.research.approved:
                    if not self._has("jev_feasibility"):  # restart between research_done and the gate
                        await self.jev_feasibility()
                    await self.await_research_approval()
                await self.seed()
            else:
                if fork_gate is not None:
                    await self.human_gate(fork_gate, note=(
                        "forked run: mutation/exploration settings and gene locks apply to the next breed; "
                        "selection settings (pressure, elites, parents) were already applied to this generation "
                        "in the parent run and take effect from the next selection"))
                await self.breed(start_generation)
            g = start_generation
            skip_to_gate = resume_at_gate
            while g < self.run.brief.generations:
                self._gen_t0.setdefault(g, time.time())
                if not skip_to_gate:
                    await self.screen(g)
                    await self.judge(g)
                skip_to_gate = False
                await self.human_gate(g)
                await self.selection(g)
                await self.commit(g)
                if g + 1 >= self.run.brief.generations:
                    await self.learn_lessons()
                if self.run.settings.render_survivors:
                    await self.render_elites(g)
                if g + 1 < self.run.brief.generations:
                    await self.breed(g + 1)
                g += 1
            await self.flush_cost()
            await self.emit("log", {"level": "info", "message": "Evolution complete — ready for the finals."})
        except asyncio.CancelledError:
            self.flush_cost_nowait()  # LLM calls already billed must still show in cost_usd_total
            raise
        except Exception as e:
            log.exception("evolution crashed")
            try:
                await self.emit("log", {"level": "error", "fatal": True,
                                        "message": f"Evolution stopped: {type(e).__name__}: {str(e)[:300]}"})
            except Exception:
                pass
        finally:
            self.breeding = False
            self.done = True

    # ------------------------------------------------------------------ cross-idea memory (v3)
    def _has(self, type_: str) -> bool:
        return any(ev.type == type_ for ev in self.log.events)

    async def load_prior_lessons(self) -> None:
        """prior_lessons_loaded: lessons from OTHER runs + cross-idea stats (guarded; never blocks the run)."""
        try:
            data = await asyncio.wait_for(load_prior(self.genebank, self.run), timeout=30)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("prior lessons failed: %s", e)
            data = {"lessons": [], "cross_idea_stats": {i: {} for i in self.run.brief.islands}, "ms": 0,
                    "backend": "none", "error": type(e).__name__}
        await self.emit("prior_lessons_loaded", data)

    def cross_stats(self, island: str) -> dict:
        for ev in reversed(self.log.events):
            if ev.type == "prior_lessons_loaded":
                return dict((ev.data.get("cross_idea_stats") or {}).get(island) or {})
        return {}

    async def learn_lessons(self) -> None:
        """Distil this run's lessons once (after the final commit); never fatal."""
        if self._has("lessons_learned"):
            return
        try:
            await learn(self.run, self.llm, self.genebank, list(self.log.events), self.emit)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # pragma: no cover - learn() already guards
            log.warning("lessons failed: %s", e)
        try:
            await self.flush_cost("lessons")
        except RuntimeError:
            raise
        except Exception:
            pass

    def _lessons_of(self, parents: list[Ad]) -> list[str]:
        out: list[str] = []
        for p in parents:
            for lid in p.lessons_used or []:
                if lid not in out:
                    out.append(lid)
        return out[:4]

    # ------------------------------------------------------------------ research (v2)
    def research_complete(self) -> bool:
        """True if the log has a research_done after the last research_started."""
        for ev in reversed(self.log.events):
            if ev.type == "research_done":
                return True
            if ev.type == "research_started":
                return False
        return False

    def _profile(self, island: str) -> Optional[IslandProfile]:
        r = self.run.research
        return r.islands.get(island) if r is not None else None

    def _findings(self, island: str) -> Optional[list[Finding]]:
        return island_findings(self.run.research, island) if self.run.research is not None else None

    async def research(self) -> None:
        """Research phase: backend.research.run_research emits research_* events through self.emit; if the
        module is missing or crashes, an in-engine synthetic dossier (clearly labelled) is emitted instead."""
        t0 = time.time()
        brief = self.run.brief
        self.researching = True
        try:
            fn = None
            try:
                from backend.research import run_research  # lazy: written by another agent, optional

                fn = run_research
            except Exception as e:
                log.warning("research module unavailable: %s", e)
                await self.emit("log", {"level": "warn", "message": (
                    f"Research module unavailable ({type(e).__name__}); using a SYNTHETIC offline dossier "
                    "(not real research).")})
            dossier: Optional[ResearchDossier] = None
            if fn is not None:
                try:
                    kw: dict[str, Any] = {}
                    try:
                        params = inspect.signature(fn).parameters
                        if "prior_lessons" in params or any(p.kind == p.VAR_KEYWORD for p in params.values()):
                            kw["prior_lessons"] = list(self.run.prior_lessons)
                    except (TypeError, ValueError):
                        pass
                    dossier = await fn(brief.idea, list(brief.islands), self.run.settings, self.llm, self.emit,
                                       genebank=self.genebank, run_id=self.run.id, base_brief=brief, **kw)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.exception("research failed")
                    await self.emit("log", {"level": "warn", "message": (
                        f"Research failed ({type(e).__name__}: {str(e)[:160]}); using a SYNTHETIC offline dossier "
                        "(not real research).")})
                    dossier = None
            if not self.research_complete():
                if isinstance(dossier, ResearchDossier) and dossier.findings:
                    await self._emit_dossier(dossier, None, t0, note="research returned without events; replayed")
                else:
                    d2, b2 = synthetic_dossier(brief.idea, list(brief.islands), brief)
                    await self._emit_dossier(d2, b2, t0, note="in-engine synthetic fallback — not real research")
            await self.flush_cost("research")
        finally:
            self.researching = False
        if not self._has("jev_feasibility"):
            await self.jev_feasibility()  # before the research commit: the Verdict node rides along
        await self._commit_research()

    async def jev_feasibility(self) -> None:
        """Jev's verdict on the idea + derived brief (CONTRACT §11). Never blocks the run: on failure a warning is
        logged and the research gate opens without it."""
        try:
            res = await asyncio.wait_for(jev_judge.feasibility(self.llm, self.run.brief, run_id=self.run.id),
                                         timeout=JEV_FEASIBILITY_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("Jev feasibility failed: %s", e)
            res = None
        if res is None:
            await self.emit("log", {"level": "warn", "jev_fallback": True, "message": (
                "Jev (independent judge agent) could not give a feasibility verdict; continuing without it.")})
        else:
            await self.emit("jev_feasibility", res)
        try:
            await self.flush_cost("Jev feasibility")
        except RuntimeError:
            raise
        except Exception:  # pragma: no cover
            pass

    async def _emit_dossier(self, d: ResearchDossier, brief: Optional[Brief], t0: float, note: str = "") -> None:
        await self.emit("research_started", {"idea": d.idea, "islands": list(self.run.brief.islands),
                                             "provider": d.provider, "plan": [], "fallback": True})
        for src in d.sources:
            await self.emit("research_source", {"source": src.model_dump(mode="json")})
        for f in d.findings:
            await self.emit("research_finding", {"finding": f.model_dump(mode="json")})
        for c in d.competitors:
            await self.emit("research_competitor", {"competitor": c.model_dump(mode="json")})
        for p in d.islands.values():
            await self.emit("research_profile", {"profile": p.model_dump(mode="json")})
        await self.emit("brief_derived", {"brief": (brief or self.run.brief).model_dump(mode="json")})
        await self.emit("research_done", {
            "provider": d.provider, "fallback_used": True, "cached": False,
            "counts": {"sources": len(d.sources), "findings": len(d.findings), "competitors": len(d.competitors)},
            "credits_used": 0, "cost_usd": 0.0, "duration_s": round(time.time() - t0, 2), "note": note})

    async def _commit_research(self) -> None:
        fn = getattr(self.genebank, "commit_research", None)
        if fn is None or self.run.research is None:
            return
        try:
            cid = await asyncio.wait_for(fn(self.run), timeout=30)
            if cid:
                await self.emit("log", {"level": "info", "message": f"Research committed to the gene bank ({cid}).",
                                        "research_commit": str(cid)})
        except Exception as e:
            log.warning("research commit failed: %s", e)
            await self.emit("log", {"level": "warn", "message": f"Gene bank research commit failed: {type(e).__name__}"})

    def research_summary(self) -> dict:
        r = self.run.research
        if r is None:
            return {}
        per = {}
        for isl in self.run.brief.islands:
            per[isl] = len([f for f in r.findings if f.island == isl and not f.dropped])
        return {"provider": r.provider, "fallback_used": r.fallback_used, "cached": r.cached,
                "sources": len(r.sources), "findings": len([f for f in r.findings if not f.dropped]),
                "competitors": len(r.competitors), "findings_per_island": per,
                "global_findings": len([f for f in r.findings if f.island is None and not f.dropped])}

    async def await_research_approval(self) -> None:
        """RESEARCH GATE: the human reviews the derived brief + findings (may drop findings / edit the brief),
        then RunManager.approve_research emits human_approve_research and releases it."""
        if self.run.settings.auto_approve_research:
            await self.emit("human_approve_research", {"brief": self.run.brief.model_dump(mode="json"),
                                                       "reason": "auto-approved (settings.auto_approve_research)",
                                                       "auto": True})
            return
        self.research_gate.clear()
        self.waiting_research = True
        await self.emit("research_awaiting_approval", {"summary": self.research_summary()})
        try:
            await self.research_gate.wait()
        finally:
            self.waiting_research = False

    async def _insights(self, island: str) -> list[dict]:
        fn = getattr(self.genebank, "prior_insights", None)
        if fn is None:
            return []
        try:
            return list(await asyncio.wait_for(fn(island), timeout=10) or [])
        except Exception as e:
            log.warning("prior insights failed: %s", e)
            return []

    # ------------------------------------------------------------------ phases
    async def seed(self) -> None:
        g = 0
        self._gen_t0[g] = time.time()
        await self.emit("generation_started", {"generation": g, "phase": "seed"})

        async def one(island: str) -> list[str]:
            priors = await self._priors(island)
            material = ""
            try:
                fn = getattr(self.genebank, "export_seed_material", None)
                if fn is not None:
                    material = str(await asyncio.wait_for(fn(self.run.brief, island), timeout=15) or "")
            except Exception as e:
                log.warning("seed material failed: %s", e)
            ads = await seed_generation(self.run.brief, island, self.run.brief.population_per_island, priors,
                                        self.llm, run_id=self.run.id, generation=g, seed_material=material,
                                        research=self.run.research, insights=await self._insights(island),
                                        lessons=list(self.run.prior_lessons), cross_stats=self.cross_stats(island))
            await self._guard_bleed(ads)
            ids = []
            for ad in ads:
                await self.emit("ad_born", {"ad": ad.model_dump(mode="json")})
                ids.append(ad.id)
            return ids

        self.breeding = True
        try:
            res = await asyncio.gather(*[one(i) for i in self.run.brief.islands])
        finally:
            self.breeding = False
        ids = [i for r in res for i in r]
        await self.emit("gen_seeded", {"generation": g, "ad_ids": ids, "count": len(ids)})
        await self.flush_cost("seeding")

    def _scan_foreign_headlines(self) -> set[str]:
        """Headlines bred for OTHER ideas: every events log in runs/ (ad_born of runs whose run_started idea differs)
        plus the gene bank's memory shadow. Cheap: lines are filtered by substring before JSON parsing."""
        idea = self.run.brief.idea
        out: set[str] = set()
        try:
            for path in self.settings.runs_dir.glob("*/events.jsonl"):
                if path.parent.name == self.run.id:
                    continue
                other, heads = None, []
                with path.open(encoding="utf-8") as fh:
                    for line in fh:
                        if '"run_started"' in line and other is None:
                            try:
                                other = ((json.loads(line).get("data") or {}).get("run") or {}).get("brief", {}).get("idea")
                            except Exception:
                                other = ""
                        elif '"ad_born"' in line:
                            try:
                                heads.append(((json.loads(line).get("data") or {}).get("ad") or {}).get("headline"))
                            except Exception:
                                pass
                if not same_idea(other, idea):
                    out.update(h for h in map(norm_headline, heads) if h)
        except Exception as e:
            log.warning("headline scan failed: %s", e)
        try:
            gb = getattr(self.genebank, "fallback", None) or self.genebank
            data = getattr(gb, "data", None)
            if isinstance(data, dict):
                runs = data.get("runs") or {}
                for a in list((data.get("ads") or {}).values()):
                    if a.get("run_id") != self.run.id and not same_idea((runs.get(a.get("run_id")) or {}).get("idea"), idea):
                        h = norm_headline(a.get("headline"))
                        if h:
                            out.add(h)
        except Exception as e:
            log.warning("gene bank headline scan failed: %s", e)
        return out

    async def _guard_bleed(self, ads: list[Ad]) -> None:
        """No idea bleed: a newborn ad whose headline exactly matches one bred for a different idea gets its hook
        mutated once (fresh LLM value) before it is born."""
        if self._foreign_heads is None:
            self._foreign_heads = await asyncio.to_thread(self._scan_foreign_headlines)
        banned = self._foreign_heads
        hits = [a for a in ads if norm_headline(a.headline) in banned]
        if not hits:
            return
        res = await asyncio.gather(*[fix_headline_bleed(a, self.run.brief, self.llm, banned) for a in hits],
                                   return_exceptions=True)
        for a, r in zip(hits, res):
            still = norm_headline(a.headline) in banned
            await self.emit("log", {"level": "warn" if still else "info", "message": (
                f"{a.id}: headline matched an ad from a different idea; "
                + ("rewrite failed, kept" if still or r is not True else "hook mutated and copy rewritten"))})

    async def _priors(self, island: str) -> dict:
        """Gene-bank priors with NO idea bleed: idea-specific keys (hook, angle, claim, cta, visual_motif) only from
        runs of THIS idea; emotion/format/audience_lens may come from any idea. A bank that cannot filter by idea
        gets its idea-specific keys dropped."""
        try:
            try:
                return await self.genebank.priors(island, idea=self.run.brief.idea) or {}
            except TypeError:
                return restrict_priors(await self.genebank.priors(island) or {}, None)
        except Exception as e:
            log.warning("priors failed: %s", e)
            return {}

    async def breed(self, g: int) -> None:
        self._gen_t0[g] = time.time()
        await self.emit("generation_started", {"generation": g, "phase": "breed"})
        islands = self.run.brief.islands
        s = self.run.settings
        migrants: dict[str, Optional[Ad]] = {i: None for i in islands}
        if s.migrate_every and s.migrate_every > 0 and g % s.migrate_every == 0 and len(islands) > 1:
            for idx, dest in enumerate(islands):
                src = islands[idx - 1]
                cands = sorted(self.ads_of(g - 1, src, ALIVE), key=lambda a: -a.primary_fitness)
                if cands:
                    migrants[dest] = cands[0]
        self.breeding = True
        try:
            res = await asyncio.gather(*[self._breed_island(g, i, migrants.get(i)) for i in islands])
        finally:
            self.breeding = False
        ids = [i for r in res for i in r]
        await self.emit("gen_seeded", {"generation": g, "ad_ids": ids, "count": len(ids)})
        await self.flush_cost("breeding")

    async def _clone(self, src: Ad, g: int, island: str, origin: str) -> Ad:
        """Copy an elite/migrant. If a locked gene differs from the source genome, the copy is rewritten
        (one REWRITE call) so headline/script actually carry the locked value, not just the genome."""
        locked = self.run.brief.locked_genes or {}
        genome = src.genome.model_dump()
        changed = [k for k, v in locked.items() if k in genome and v is not None and genome[k] != v]
        for k in changed:
            genome[k] = locked[k]
        if changed:
            brief = self.run.brief
            ctx = {"brief": brief.model_dump(), "island": island, "genome": genome, "genes": [],
                   "run_id": self.run.id, "salt": [g, [src.id], origin, "lock-rewrite"]}
            user = json.dumps({"product": brief.product, "brand": brief.brand, "island_market": island,
                               "brand_rules": brief.brand_rules, "banned_claims": brief.banned_claims,
                               "genome": genome, "genes_to_mutate": [],
                               "parent_headlines": [src.headline]}, ensure_ascii=False, indent=1)
            try:
                out = await self.llm.complete_json("crossover", REWRITE_SYSTEM, user, REWRITE_SCHEMA, tier="smart",
                                                   temperature=0.7, context=ctx)
                fields = {**genome, "headline": out.get("headline"), "script": out.get("script"),
                          "species_name": out.get("species_name") or src.species_name}
                return make_ad(fields, run_id=self.run.id, generation=g, island=island, brief=brief,
                               origin=origin, parents=[src.id], mutated=changed, inspired_by=self._keep(src, island),
                               lessons_used=list(src.lessons_used or []))
            except Exception as e:  # fall back to the template copy (still coherent with the genome)
                log.warning("lock rewrite failed for %s: %s", src.id, e)
                return make_ad(dict(genome), run_id=self.run.id, generation=g, island=island, brief=brief,
                               origin=origin, parents=[src.id], mutated=changed, inspired_by=self._keep(src, island),
                               lessons_used=list(src.lessons_used or []))
        return Ad(run_id=self.run.id, generation=g, island=island, parents=[src.id], origin=origin,
                  mutated_genes=[], inspired_by=self._keep(src, island), lessons_used=list(src.lessons_used or []),
                  genome=genome, headline=src.headline,
                  script=src.script, species_name=src.species_name)

    def _keep(self, src: Ad, island: str) -> list[str]:
        """inspired_by carried by a copy: never a dropped/unknown finding (migrants keep the findings of their
        home island — they are still what inspired the concept)."""
        r = self.run.research
        if r is None:
            return list(src.inspired_by or [])
        ok = {f.id for f in r.findings if not f.dropped}
        return [i for i in (src.inspired_by or []) if i in ok]

    def _late_rescues(self, prev: int, island: str) -> list[Ad]:
        """Ads on `island` from ANY earlier generation that were rescued after the previous breed
        started (e.g. a graveyard rescue at a later gate). They join the parent pool."""
        start_seq = None
        for ev in reversed(self.log.events):
            if ev.type == "generation_started" and int(ev.data.get("generation", -1)) == prev:
                start_seq = ev.seq
                break
        out: list[Ad] = []
        for ev in self.log.events:
            if ev.type != "human_rescue" or (start_seq is not None and ev.seq < start_seq):
                continue
            a = self.run.ads.get(ev.data.get("ad_id"))
            if a is not None and a.island == island and a.generation <= prev and a.status == AdStatus.rescued:
                out.append(a)
        return out

    async def _breed_island(self, g: int, island: str, migrant_src: Optional[Ad]) -> list[str]:
        prev = g - 1
        pop = self.run.brief.population_per_island
        s = self.run.settings
        sel = self._last_selection(prev, island) or {}
        usable = lambda a: a is not None and a.status in ALIVE  # noqa: E731
        elites = [self.run.ads.get(i) for i in sel.get("elites", [])]
        elites = [a for a in elites if usable(a)]
        parents = [self.run.ads.get(i) for i in sel.get("parents", [])]
        parents = [a for a in parents if usable(a)]
        rescued = [a for a in self.ads_of(prev, island) if a.status == AdStatus.rescued]
        rescued += self._late_rescues(prev, island)
        pool: list[Ad] = list({a.id: a for a in elites + parents + rescued}.values())
        if not sel:  # e.g. selection never ran: fall back to the best survivors
            pool = sorted(self.ads_of(prev, island, ALIVE), key=lambda a: -a.primary_fitness)[: max(2, s.parents_count)]
            elites = pool[: s.elite_count]
            pool = list({a.id: a for a in pool + rescued}.values())
        new: list[Ad] = []
        if not pool:
            await self.emit("log", {"level": "warn", "message": f"{island}: no surviving parents in gen {prev}; reseeding"})
            ads = await seed_generation(self.run.brief, island, pop, await self._priors(island), self.llm,
                                        run_id=self.run.id, generation=g, research=self.run.research,
                                        insights=await self._insights(island),
                                        lessons=list(self.run.prior_lessons), cross_stats=self.cross_stats(island))
            new = ads
        else:
            clones = [self._clone(e, g, island, "elite") for e in elites[:pop]]
            if migrant_src is not None and len(clones) < pop:
                clones.append(self._clone(migrant_src, g, island, "migrant"))
            for r in await asyncio.gather(*clones, return_exceptions=True):
                if isinstance(r, Ad):
                    new.append(r)
                else:
                    log.warning("clone failed: %s", r)
            priors = await self._priors(island)
            rng = self._rng("breed", g, island)
            weights = [0.05 + max(0.0, a.primary_fitness) ** 2 for a in pool]
            jobs = []
            # every rescued ad breeds at least once (the breeder asked for it; low fitness would
            # otherwise make it a parent in name only)
            forced = [a for a in pool if a.status == AdStatus.rescued]
            for j in range(max(0, pop - len(new))):
                if len(pool) > 1:
                    a = forced[j] if j < len(forced) else rng.choices(pool, weights=weights, k=1)[0]
                    rest = [(p, w) for p, w in zip(pool, weights) if p.id != a.id]
                    b = rng.choices([p for p, _ in rest], weights=[w for _, w in rest], k=1)[0]
                    pair = [a, b]
                else:
                    pair = [pool[0]]
                jobs.append(make_child(pair, brief=self.run.brief, island=island, generation=g, run_id=self.run.id,
                                       settings=s, priors=priors, llm=self.llm, rng=random.Random(rng.random()),
                                       force_mutation=len(pair) == 1, findings=self._findings(island)))
            results = await asyncio.gather(*jobs, return_exceptions=True)
            for r in results:
                if isinstance(r, Ad):
                    if not r.lessons_used:  # children inherit the union of their parents' lessons (max 4)
                        r.lessons_used = self._lessons_of([self.run.ads[p] for p in r.parents if p in self.run.ads])
                    new.append(r)
                else:
                    log.warning("child failed: %s", r)
        await self._guard_bleed(new[:pop])
        ids = []
        for ad in new[:pop]:
            await self.emit("ad_born", {"ad": ad.model_dump(mode="json")})
            ids.append(ad.id)
            # A veto can arrive while children are in flight: a child of a vetoed parent is vetoed at
            # birth so a vetoed lineage never breeds or reaches the finals.
            bad = [p for p in ad.parents if (self.run.ads.get(p) is not None
                                             and self.run.ads[p].status == AdStatus.vetoed)]
            if bad:
                await self.emit("human_veto", {"ad_id": ad.id, "lineage_ad_ids": [ad.id],
                                               "reason": f"parent {bad[0]} was vetoed while this child was being bred",
                                               "auto": True})
        return ids

    async def screen(self, g: int) -> None:
        ads = self.ads_of(g, None, (AdStatus.alive,))
        # Unchanged elite/migrant copies already passed both predators as their source ad: carry the verdict
        # over instead of re-rolling a non-deterministic LLM check on identical copy.
        carried = []
        for ad in ads:
            src = self.run.ads.get(ad.parents[0]) if ad.origin in ("elite", "migrant") and ad.parents else None
            if (src is not None and src.killed_by not in ("predator_brand", "predator_truth")
                    and src.headline == ad.headline and src.script == ad.script):
                carried.append(ad)
        for ad in carried:
            for predator in ("predator_brand", "predator_truth"):
                await self.emit("predator_verdict", {"ad_id": ad.id, "predator": predator, "verdict": "pass",
                                                     "reason": f"unchanged copy of {ad.parents[0]}; verdict carried over",
                                                     "judge": SOURCE_LABELS[predator], "carried": True})
        carried_ids = {a.id for a in carried}
        ads = [a for a in ads if a.id not in carried_ids]
        if not ads:
            return
        verdicts = await screen(ads, self.run.brief, self.llm, context={"run_id": self.run.id, "generation": g},
                                research=self.run.research)
        kills: dict[str, tuple[str, str]] = {}
        for ad_id, predator, verdict, reason in verdicts:
            judge = SOURCE_LABELS[predator]
            if reason.startswith(MOCK_FALLBACK_TAG):
                judge += " · mock fallback (LLM call failed)"
            await self.emit("predator_verdict", {"ad_id": ad_id, "predator": predator, "verdict": verdict,
                                                 "reason": reason, "judge": judge})
            if verdict == "kill" and ad_id not in kills:
                kills[ad_id] = (predator, reason)
        for ad_id, (predator, reason) in kills.items():
            who = "Brand-safety predator" if predator == "predator_brand" else "Truth predator"
            await self.emit("ad_killed", {"ad_id": ad_id, "generation": g, "killed_by": predator,
                                          "cause_of_death": f"{who}: {reason}"})
        await self.flush_cost("predators")

    def _get_mirofish(self) -> Any:
        if self._mirofish is None:
            try:
                from backend.judges.mirofish import MiroFishJudge  # lazy, optional

                self._mirofish = MiroFishJudge()
            except Exception as e:
                log.warning("MiroFish judge unavailable: %s", e)
                self._mirofish = False
        return self._mirofish or None

    async def _feed(self, ad_id: str, island: str, actor: str, action: str, text: str) -> None:
        await self.emit("feed_post", {"ad_id": ad_id, "island": island, "actor": actor, "action": action, "text": text})

    async def _judge_island(self, g: int, island: str) -> None:
        ads = self.ads_of(g, island, ALIVE)
        t0 = time.time()
        mode = self.run.settings.judge
        reactions: list[Reaction] = []
        judge_label, judge_kind, fallback, note = SOURCE_LABELS["local_crowd"], "local_crowd", False, ""
        if ads and mode in ("auto", "mirofish"):
            mf = self._get_mirofish() if self.settings.mirofish_url else None
            ok = False
            if mf is not None:
                try:
                    ok = bool(await asyncio.wait_for(mf.available(), timeout=10))
                except Exception:
                    ok = False
            warm_fn = getattr(mf, "is_warm", None) if ok else None
            if ok and warm_fn is not None and not warm_fn(island, self.run.brief):
                # One-time island setup takes minutes (MIROFISH_SETUP_TIMEOUT_S). Never run it inside the
                # per-generation timeout: start it in the background (it fills the cache) and use the
                # local panel for this generation.
                ok = False
                started = mf.warm_in_background(island, self.run.brief)
                fallback = True
                err = (getattr(mf, "last_setup_error", {}) or {}).get(island)
                note = ("MiroFish island setup running in the background (cold cache); local LLM panel used "
                        "for this generation" if started else "MiroFish setup could not start; local LLM panel used")
                if err:
                    note += f" (last setup error: {err[:120]})"
            elif ok:
                try:
                    reactions = list(await asyncio.wait_for(mf.evaluate(ads, island, self.run.brief, self._feed),
                                                            timeout=self.settings.mirofish_timeout_s))
                    judge_label, judge_kind = mf.label, "mirofish"
                except Exception as e:
                    fallback = True
                    note = f"MiroFish failed ({type(e).__name__}); local LLM panel used instead"
                    reactions = []
            elif fallback:
                pass  # note already set (background setup)
            elif self.settings.mirofish_url or mode == "mirofish":
                fallback = True
                note = "MiroFish unreachable; local LLM panel used instead"
            else:
                note = "MiroFish not configured; local LLM panel"
        have = {r.ad_id for r in reactions}
        missing = [a for a in ads if a.id not in have]
        if missing:
            if reactions:
                note = (note + "; " if note else "") + f"{len(missing)} ads scored by local panel"
            async def feed_round(isl: str, picks: list, ad_ids: list, n_twins: int) -> None:
                await self.emit("feed_round", {"island": isl, "generation": g, "picks": picks,
                                               "ad_ids": ad_ids, "n_twins": n_twins})

            reactions += await self.local_crowd.evaluate(missing, island, self.run.brief, self._feed,
                                                         profile=self._profile(island), on_twin=self._twin_reacted,
                                                         on_feed_round=feed_round)
        for r in reactions:
            if r.ad_id not in self.run.ads:
                continue
            await self.emit("ad_scored", {"ad_id": r.ad_id, "reaction": r.model_dump(mode="json"),
                                          "fitness": {r.judge_kind: r.score}})
        if missing and judge_kind == "mirofish" and not reactions:
            judge_label, judge_kind = SOURCE_LABELS["local_crowd"], "local_crowd"
        jev_note = await self._jev_island(g, island, ads)
        if jev_note:
            note = (note + "; " if note else "") + jev_note
        await self.emit("judging_done", {"generation": g, "island": island, "judge": judge_label,
                                         "judge_kind": judge_kind, "duration_s": round(time.time() - t0, 2),
                                         "fallback_used": fallback, "note": note})

    async def _jev_island(self, g: int, island: str, ads: list[Ad]) -> str:
        """Jev scores ALL of the island's crowd-judged ads in ONE call; fitness["jev"] = score/10 and
        fitness["ensemble"] = (1-w)*crowd + w*jev. On failure: crowd-only fitness + a warning. Returns a note."""
        targets = [self.run.ads[a.id] for a in ads
                   if a.id in self.run.ads and crowd_fitness(self.run.ads[a.id].fitness) is not None]
        if not targets:
            return ""
        try:
            res = await asyncio.wait_for(jev_judge.score_ads(self.llm, self.run.brief, targets, island,
                                                             run_id=self.run.id, generation=g),
                                         timeout=JEV_SCORE_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("Jev scoring failed for %s gen %s: %s", island, g, e)
            res = None
        if not res:
            await self.emit("log", {"level": "warn", "jev_fallback": True, "island": island, "generation": g,
                                    "message": (f"Jev (independent judge agent) unavailable for {island} gen {g}; "
                                                "selection uses crowd-only fitness for these ads.")})
            return "Jev unavailable: crowd-only fitness"
        model = "mock LLM (offline)" if getattr(self.llm, "is_mock", False) else self.llm.model_for("judge")
        w = self.run.settings.jev_weight
        n = 0
        for ad in targets:
            r = res.get(ad.id)
            if not r:
                continue
            fit = dict(ad.fitness)
            jv = round(r["score"] / 10.0, 4)
            fit["jev"] = jv
            fit["ensemble"] = ensemble_fitness(crowd_fitness(fit) or 0.0, jv, w)
            reaction = Reaction(ad_id=ad.id, judge=SOURCE_LABELS["jev"], judge_kind="jev", island=island, score=jv,
                                metrics={**r["metrics"], "overall": r["score"]}, quote=r["quote"] or None,
                                persona="Jev", provenance=f"Jev · {model}", simulated=True)
            await self.emit("jev_scored", {"ad_id": ad.id, "island": island, "generation": g, "score": r["score"],
                                           "metrics": r["metrics"], "quote": r["quote"], "model": model,
                                           "jev_weight": w, "reaction": reaction.model_dump(mode="json"),
                                           "fitness": fit})
            n += 1
        if n < len(targets):
            await self.emit("log", {"level": "warn", "island": island, "generation": g, "message": (
                f"Jev skipped {len(targets) - n} of {len(targets)} {island} ads; those keep crowd-only fitness.")})
        return f"Jev scored {n}/{len(targets)}"

    async def _twin_reacted(self, ad_id: str, twin_id: str, island: str, score: float, would: str,
                            metrics: dict, quote: str) -> None:
        await self.emit("twin_reacted", {"ad_id": ad_id, "twin_id": twin_id, "island": island, "score": score,
                                         "would": would, "metrics": metrics, "quote": quote})

    async def _ensure_crowd(self, island: str) -> None:
        """Persistent crowd (CONTRACT §10): assembled once per island before gen 0 is judged (crowd_assembled),
        then reused by every generation. A restarted/forked run rebuilds it from run.twins (no new event)."""
        mine = [t for t in self.run.twins.values() if t.island == island]
        if not mine:
            try:
                twins, reused, new = await assemble_crowd(
                    run_id=self.run.id, idea=self.run.brief.idea, island=island, brief=self.run.brief, llm=self.llm,
                    genebank=self.genebank, profile=self._profile(island), findings=self._findings(island),
                    exclude=set(self.run.twins))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never fatal: the panel falls back to per-run personas
                log.warning("crowd assembly failed for %s: %s", island, e)
                return
            if not twins:
                return
            await self.emit("crowd_assembled", {"island": island, "twins": [t.model_dump(mode="json") for t in twins],
                                                "reused": reused, "new": new})
            mine = [t for t in self.run.twins.values() if t.island == island] or twins
        if self.local_crowd.twins.get(island) is None:
            self.local_crowd.set_crowd(island, mine)

    async def judge(self, g: int) -> None:
        await asyncio.gather(*[self._ensure_crowd(i) for i in self.run.brief.islands])
        await asyncio.gather(*[self._judge_island(g, i) for i in self.run.brief.islands])
        await self.flush_cost("crowd panel")

    def summary(self, g: int) -> dict:
        out = {}
        for island in self.run.brief.islands:
            ads = self.ads_of(g, island)
            alive = [a for a in ads if a.status in ALIVE]
            fits = [a.primary_fitness for a in alive if a.fitness]
            out[island] = {"alive": len(alive), "dead": len(ads) - len(alive),
                           "best_fitness": round(max(fits), 4) if fits else 0.0,
                           "mean_fitness": round(sum(fits) / len(fits), 4) if fits else 0.0}
        return out

    async def human_gate(self, g: int, note: str = "") -> None:
        if self.run.settings.auto_approve:
            return
        self.gate.clear()
        self.waiting_gate = g
        data = {"generation": g, "summary": self.summary(g)}
        if note:
            data["note"] = note
        await self.emit("awaiting_approval", data)
        try:
            await self.gate.wait()
        finally:
            self.waiting_gate = None

    def _cause(self, ad: Ad, cutoff: float) -> str:
        r = self.reactions.get(ad.id) or {}
        who = f"{ad.island} crowd" if r.get("judge_kind") == "mirofish" else f"{ad.island} panel"
        q = (r.get("quote") or "").strip()
        f = ad.primary_fitness
        crowd, jv = crowd_fitness(ad.fitness), ad.fitness.get("jev")
        if crowd is not None and jv is not None:
            def two(x: float) -> str:
                t = f"{x:.2f}"
                return t[1:] if t.startswith("0.") else t
            jq = str((self.jev.get(ad.id) or {}).get("quote") or "").strip()
            s = f"crowd {two(crowd)} · Jev {jv * 10:.1f}/10" + (f" — '{jq[:80]}'" if jq else "")
            if q:
                s += f" · {who}: '{q[:70]}'"
            return f"{s} — ensemble fitness {f:.2f} < cutoff {cutoff:.2f}, outcompeted"
        if q:
            return f"{who}: '{q[:90]}' — fitness {f:.2f} < cutoff {cutoff:.2f}, outcompeted"
        return f"outcompeted (fitness {f:.2f} < cutoff {cutoff:.2f})"

    async def selection(self, g: int) -> None:
        s = self.run.settings
        for island in self.run.brief.islands:
            ads = self.ads_of(g, island)
            elites, parents, culled = select(ads, s, self._rng("select", g, island))
            kept = [a for a in elites + parents if a.status != AdStatus.rescued]
            cutoff = min((a.primary_fitness for a in kept), default=0.0)
            await self.emit("selection_done", {
                "generation": g, "island": island, "elites": [a.id for a in elites],
                "parents": [a.id for a in parents], "culled": [a.id for a in culled],
                "tournament_size": tournament_size(s.selection_pressure), "cutoff": round(cutoff, 4),
                "selection_pressure": s.selection_pressure})
            for a in culled:
                await self.emit("ad_culled", {"ad_id": a.id, "generation": g, "cause_of_death": self._cause(a, cutoff)})

    async def commit(self, g: int) -> None:
        commits: dict[str, str] = {}
        stats: dict[str, dict] = {}
        for island in self.run.brief.islands:
            try:
                commits[island] = str(await self.genebank.commit_generation(self.run, g, island))
            except Exception as e:
                log.warning("commit failed: %s", e)
                commits[island] = f"local-{g}-{island}"
            sm = self.summary(g)[island]
            stats[island] = {"best": sm["best_fitness"], "mean": sm["mean_fitness"], "alive": sm["alive"]}
        await self.emit("generation_committed", {
            "generation": g, "commits": commits, "stats": stats,
            "duration_s": round(time.time() - self._gen_t0.get(g, time.time()), 2),
            "genebank": getattr(self.genebank, "name", "memory")})

    async def render_elites(self, g: int, ad_ids: Optional[list[str]] = None) -> int:
        try:
            from backend.render.fal_render import render_key_image  # lazy, optional
        except Exception as e:
            log.info("render module unavailable: %s", e)
            return 0
        if ad_ids is None:
            ad_ids = []
            for island in self.run.brief.islands:
                ad_ids += (self._last_selection(g, island) or {}).get("elites", [])
        run_dir = self.settings.runs_dir / self.run.id

        async def one(aid: str) -> int:
            ad = self.run.ads.get(aid)
            if ad is None or any(x.kind == "image" for x in ad.assets):
                return 0
            try:
                asset = await render_key_image(ad, self.run.brief, run_dir)
            except Exception as e:
                await self.emit("log", {"level": "warn", "message": f"render failed for {aid}: {type(e).__name__}: {str(e)[:160]}"})
                return 0
            await self.emit("asset_rendered", {"ad_id": aid, "asset": asset.model_dump(mode="json")})
            if asset.cost_usd > 0:
                total = round(self.run.cost_usd_total + asset.cost_usd, 6)
                await self.emit("cost_update", {"delta_usd": asset.cost_usd, "total_usd": total,
                                                "item": f"render {aid} ({asset.model})", "category": "render"})
            return 1

        return sum(await asyncio.gather(*[one(a) for a in ad_ids]))


# --------------------------------------------------------------------------- #
# In-engine synthetic research fallback (used only if backend/research.py is missing or crashes).
# Everything here is labelled provider="synthetic", has no sources and claims nothing specific.
# --------------------------------------------------------------------------- #

_ISLAND_HINTS: dict[str, dict[str, Any]] = {
    "UK": {"persona_hints": ["urban commuters 25-40", "students and young professionals", "local regulars 45-65",
                             "remote workers using cafés as offices"],
           "culture": "Understatement and dry humour land better than hype; neighbourhood loyalty matters.",
           "channels": "Instagram, TikTok and out-of-home near transport hubs are typical launch channels.",
           "regulation": "UK ads follow the CAP Code (ASA): no misleading or unsubstantiated claims; health claims are tightly restricted."},
    "Japan": {"persona_hints": ["office workers 25-45", "university students", "seasonal-limited-edition fans",
                                "konbini-coffee regulars"],
              "culture": "Seasonal limited editions (kisetsu gentei) and craftsmanship cues are valued; avoid loud hard-sell.",
              "channels": "LINE, Instagram, X and in-store POP are typical launch channels.",
              "regulation": "Japan's Act against Unjustifiable Premiums and Misleading Representations restricts exaggerated or misleading claims."},
    "US": {"persona_hints": ["suburban parents 30-45", "Gen Z coffee-shop regulars", "busy professionals",
                             "seasonal-drink enthusiasts"],
           "culture": "Bold, upbeat, personal-benefit messaging; seasonal drinks are a cultural ritual.",
           "channels": "Instagram, TikTok and app-based loyalty pushes are typical launch channels.",
           "regulation": "FTC rules: claims must be truthful and substantiated; endorsements must be disclosed."},
}


def _season(island: str) -> str:
    m = time.localtime().tm_mon
    south = island.lower() in ("australia", "au", "nz", "new zealand", "brazil", "south africa", "argentina")
    names = ["winter", "spring", "summer", "autumn"] if not south else ["summer", "autumn", "winter", "spring"]
    season = names[(m % 12) // 3]
    holiday = " Holiday/gifting season is underway." if m in (11, 12) else ""
    return f"Launch month {time.strftime('%B')}: {season} in {island}.{holiday}"


def _brand_from_idea(idea: str) -> str:
    """'A London specialty café launching a winter drink' -> 'London specialty café' (placeholder brand)."""
    import re

    head = re.split(r"\b(launching|opening|introducing|selling|offering|with|that|for)\b", idea.strip(), 1,
                     flags=re.I)[0].strip(" ,.-")
    head = re.sub(r"^(a|an|the|our|my)\s+", "", head, flags=re.I).strip()
    return (head[:60] or "Your brand") + " (placeholder — edit at the research gate)"


def synthetic_dossier(idea: str, islands: list[str], base: Brief) -> tuple[ResearchDossier, Brief]:
    """A generic, clearly-labelled synthetic dossier + derived brief from the idea alone (no network, no LLM)."""
    import hashlib

    def fid(*parts: str) -> str:
        return "fnd_" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]

    tag = "[synthetic] "
    findings: list[Finding] = []
    profiles: dict[str, IslandProfile] = {}
    for isl in islands:
        h = _ISLAND_HINTS.get(isl, {"persona_hints": ["young urban adults", "families", "older locals"],
                                    "culture": f"Local tone and references matter in {isl}.",
                                    "channels": "Social video and local out-of-home are typical launch channels.",
                                    "regulation": "Local advertising law prohibits misleading or unsubstantiated claims."})
        rows = [("demographics", f"Likely core buyers in {isl}: " + ", ".join(h["persona_hints"][:3]) + "."),
                ("seasonal", _season(isl)),
                ("culture", h["culture"]),
                ("channels", h["channels"]),
                ("regulation", h["regulation"])]
        ids = []
        for cat, text in rows:
            f = Finding(id=fid(idea, isl, cat), island=isl, category=cat, text=tag + text, source_ids=[],
                        confidence=0.3, provider="synthetic")
            findings.append(f)
            ids.append(f.id)
        profiles[isl] = IslandProfile(island=isl, audience_notes=tag + f"Generic audience sketch for {isl} (no research).",
                                      persona_hints=list(h["persona_hints"]), seasonal_context=_season(isl),
                                      cultural_notes=h["culture"], finding_ids=ids)
    findings.append(Finding(id=fid(idea, "global", "competitors"), island=None, category="competitors",
                            text=tag + "Incumbents in this category usually compete on convenience and price; "
                                       "craft, place and story are the open angles.",
                            source_ids=[], confidence=0.3, provider="synthetic"))
    dossier = ResearchDossier(idea=idea, provider="synthetic", fallback_used=True, findings=findings, islands=profiles)
    if idea.strip() == Brief().idea:
        brief = base.model_copy(deep=True)
    else:
        brief = base.model_copy(update={
            "product": idea.strip()[:120],
            "brand": _brand_from_idea(idea),
            "audience_notes": "Synthetic placeholder — no research was available. Edit at the research gate.",
            "brand_rules": ["Tone is warm and credible", "No health claims", "No discount or price-promotion language",
                            "Follow each market's advertising rules"],
        }, deep=True)
    return dossier, brief
