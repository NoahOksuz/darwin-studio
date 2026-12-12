"""The evolution loop (CONTRACT §3) for one run.

Rule: Evolution never mutates `run` directly. It reads state, decides, and emits events; the state
reducer (backend/state.py, attached as an EventLog state hook) updates the Run. Hence the live Run and
a replay of events.jsonl are always identical.

    evo = Evolution(run, eventlog, llm, genebank)
    await evo.run_loop()                                     # fresh run: seed gen 0 ... last gen
    await evo.run_loop(start_generation=g+1, fork_gate=g)    # forked run: gate, then breed g+1 ...
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any, Optional

from backend.config import get_settings
from backend.eventlog import EventLog
from backend.judges.local_crowd import LocalCrowd
from backend.llm import LLM
from backend.models import SOURCE_LABELS, Ad, AdStatus, Reaction, Run
from backend.llm import REWRITE_SCHEMA
from backend.operators import REWRITE_SYSTEM, make_child, select, tournament_size
from backend.predators import MOCK_FALLBACK_TAG, screen
from backend.seeding import make_ad, seed_generation

log = logging.getLogger("darwin.evolution")

PACED = {"ad_born", "ad_killed", "ad_scored", "feed_post", "ad_culled"}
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
        self.reactions: dict[str, dict] = {}
        self.local_crowd = LocalCrowd(llm, run.id, self.settings.runs_dir)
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
        `start_generation` (server restart) — re-await that gate, then continue normally."""
        try:
            if resume_at_gate:
                pass
            elif start_generation == 0:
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
                                        self.llm, run_id=self.run.id, generation=g, seed_material=material)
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

    async def _priors(self, island: str) -> dict:
        try:
            return await self.genebank.priors(island) or {}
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
                               origin=origin, parents=[src.id], mutated=changed)
            except Exception as e:  # fall back to the template copy (still coherent with the genome)
                log.warning("lock rewrite failed for %s: %s", src.id, e)
                return make_ad(dict(genome), run_id=self.run.id, generation=g, island=island, brief=brief,
                               origin=origin, parents=[src.id], mutated=changed)
        return Ad(run_id=self.run.id, generation=g, island=island, parents=[src.id], origin=origin,
                  mutated_genes=[], genome=genome, headline=src.headline, script=src.script,
                  species_name=src.species_name)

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
                                        run_id=self.run.id, generation=g)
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
                                       force_mutation=len(pair) == 1))
            results = await asyncio.gather(*jobs, return_exceptions=True)
            for r in results:
                if isinstance(r, Ad):
                    new.append(r)
                else:
                    log.warning("child failed: %s", r)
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
        if not ads:
            return
        verdicts = await screen(ads, self.run.brief, self.llm, context={"run_id": self.run.id, "generation": g})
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
            reactions += await self.local_crowd.evaluate(missing, island, self.run.brief, self._feed)
        for r in reactions:
            if r.ad_id not in self.run.ads:
                continue
            await self.emit("ad_scored", {"ad_id": r.ad_id, "reaction": r.model_dump(mode="json"),
                                          "fitness": {r.judge_kind: r.score}})
        if missing and judge_kind == "mirofish" and not reactions:
            judge_label, judge_kind = SOURCE_LABELS["local_crowd"], "local_crowd"
        await self.emit("judging_done", {"generation": g, "island": island, "judge": judge_label,
                                         "judge_kind": judge_kind, "duration_s": round(time.time() - t0, 2),
                                         "fallback_used": fallback, "note": note})

    async def judge(self, g: int) -> None:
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
