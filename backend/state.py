"""State reducer: apply_event(run, ev) -> run.  Mirrors frontend/src/state/reducer.ts.

The reducer MUTATES `run` in place and returns it (cheap; the live backend keeps one Run per run).
`replay(events)` builds a Run from scratch. It never does I/O and never raises on unknown/odd data.

| event                 | effect on Run                                                                     |
|-----------------------|-----------------------------------------------------------------------------------|
| run_started           | copy every field of data.run (a Run without ads) into run; ads kept; status=running |
| prior_lessons_loaded  | run.prior_lessons = data.lessons (Lessons from OTHER runs; cross_idea_stats display only) |
| lessons_learned       | run.lessons = data.lessons (distilled from THIS run; data.commit display only)      |
| crowd_assembled       | run.twins[t.id] = t for each Twin in data.twins (the island's persistent crowd;     |
|                       |   reused/new are display only)                                                     |
| twin_reacted          | no-op (per-twin reaction; the aggregated Reaction arrives with ad_scored)          |
| feed_round            | no-op (comparative feed picks; the blended crowd score arrives with ad_scored)     |
| jev_feasibility       | run.jev_feasibility = JevFeasibility(data) (Jev's research-gate verdict)           |
| jev_scored            | ad.fitness.update(data.fitness) (full map incl. jev = score/10 and ensemble)       |
| run_forked            | parent_run_id=data.parent_run_id; forked_from_generation=data.from_generation      |
| research_started      | run.research = ResearchDossier(idea=data.idea, provider=data.provider) (fresh: a    |
|                       |   restarted research phase replaces the old dossier); run.status="researching"     |
| research_query        | no-op (progress display only)                                                      |
| research_source       | research.sources: append data.source (replace same id)                             |
| research_finding      | research.findings: append data.finding (replace same id)                           |
| research_competitor   | research.competitors: append data.competitor (replace same name+island)            |
| research_profile      | research.islands[profile.island] = data.profile                                    |
| brief_derived         | run.brief = data.brief, but idea, islands, population_per_island, generations,     |
|                       |   locked_genes and product_image_url are kept from the current brief (immutable)   |
| research_done         | research.provider/fallback_used/cached/credits_used/cost_usd/duration_s = data.*   |
| research_awaiting_approval | run.status="awaiting_research_approval"                                       |
| human_drop_finding    | research.findings[data.finding_id].dropped = True                                  |
| human_approve_research| run.brief = data.brief (same immutable fields kept as brief_derived);              |
|                       |   research.approved=True; run.status="running"                                     |
| generation_started    | ensure generations[g] (create if missing); its status="breeding";                  |
|                       | current_generation=g; run.status="running"                                         |
| ad_born               | ads[ad.id]=data.ad; append id to generations[ad.generation].ad_ids (create gen)    |
| gen_seeded            | generations[g].status="screening"                                                  |
| predator_verdict      | no-op (informational)                                                              |
| ad_killed             | ad.status=dead; ad.killed_by; ad.cause_of_death                                    |
| feed_post             | no-op                                                                               |
| ad_scored             | ad.fitness.update(data.fitness); generation of ad -> status "judging"              |
| judging_done          | generations[g].judge_used=data.judge; fallback_used |= data.fallback_used         |
| awaiting_approval     | generations[g].status="awaiting_approval"; run.status="awaiting_approval"          |
| human_veto            | each id in data.lineage_ad_ids: status=vetoed, killed_by=human_veto,               |
|                       |   cause_of_death="Vetoed by breeder: <reason>"                                     |
| human_rescue          | ad.status=rescued; killed_by=None; cause_of_death=None                             |
| human_lock_gene       | brief.locked_genes[gene]=value (value null -> remove key)                          |
| human_set_pressure    | settings = data.settings (full BreederSettings); if jev_weight changed: every ad of |
|                       |   current_generation with jev + crowd fitness gets ensemble recomputed            |
| human_approve         | generations[g].status="approved"; run.status="running" (if it was awaiting)        |
| selection_done        | no-op (informational)                                                              |
| ad_culled             | ad.status=dead; killed_by=selection; cause_of_death                                 |
| generation_committed  | generations[g].commits=data.commits; status="committed"; duration_s if present     |
| asset_rendered        | ad.assets.append(asset); ad.cost_usd += asset.cost_usd                             |
| cost_update           | run.cost_usd_total = data.total_usd                                                |
| finals_started        | run.finals = data.finals; run.status="finals"                                      |
| finals_exported       | no-op                                                                               |
| finals_imported       | per ad: fitness[judge_kind] = mean score of its NON-simulated reactions;            |
|                       |   if any reactions: finals.brox_imported=True; finals.brox_source=data.source       |
| vote_cast             | finals.votes = data.votes                                                          |
| run_finished          | run.status="finished"; finals.voting_open=False                                    |
| log                   | no-op, except data.fatal == true -> run.status="error"                             |
| genebank_query        | no-op                                                                               |
| scripts_generated     | run.scripts[ad_id] = AdScripts(scripts=data.scripts) (a regeneration replaces the   |
|                       |   ad's whole entry: new scripts, no scores/selection/voice yet)  (CONTRACT §13)    |
| script_scored         | run.scripts[ad_id].scores[score.script_id] = data.score                            |
| script_selected       | entry.selected = data.script_id; selected_by = data.by; selected_reason = reason   |
| voice_matched         | entry.voice[data.script_id] = data.choice (VoiceChoice)                            |
| voiceover_rendered    | entry.voiceovers[data.script_id] = data.asset (Asset kind "audio"); ad.assets and   |
|                       |   cost are NOT touched (spend arrives with its own cost_update)                    |
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from backend.models import (Ad, AdScripts, AdStatus, Asset, BreederSettings, Brief, Competitor, Event, Finals,
                            Finding, Generation, IslandProfile, JevFeasibility, Lesson, ResearchDossier, Run,
                            ScriptScore, Source, Twin, VideoScript, VoiceChoice, crowd_fitness, ensemble_fitness)

log = logging.getLogger("darwin.state")


def _gen(run: Run, index: int) -> Generation:
    for g in run.generations:
        if g.index == index:
            return g
    g = Generation(index=index)
    run.generations.append(g)
    run.generations.sort(key=lambda x: x.index)
    return g


# Brief fields the research phase may never change (set by the human at create time / by gene locks).
IMMUTABLE_BRIEF_FIELDS = ("idea", "islands", "population_per_island", "generations", "locked_genes", "product_image_url")


def _merge_brief(run: Run, data: dict) -> Brief:
    cur = run.brief.model_dump()
    new = {**cur, **{k: v for k, v in (data or {}).items() if k in Brief.model_fields}}
    for k in IMMUTABLE_BRIEF_FIELDS:
        new[k] = cur[k]
    return Brief.model_validate(new)


def _research(run: Run) -> ResearchDossier:
    if run.research is None:
        run.research = ResearchDossier(idea=run.brief.idea)
    return run.research


def apply_event(run: Run, ev: Event) -> Run:
    try:
        _apply(run, ev)
    except Exception as e:  # a bad event must never break state
        log.warning("reducer ignored %s #%s: %s", ev.type, ev.seq, e)
    return run


def _apply(run: Run, ev: Event) -> None:
    t, d = ev.type, ev.data or {}

    if t == "run_started":
        src = dict(d.get("run") or {})
        src.pop("ads", None)
        base = Run.model_validate({**src, "brief": src.get("brief") or run.brief.model_dump()})
        for field in Run.model_fields:
            if field == "ads":
                continue
            setattr(run, field, getattr(base, field))
        run.status = "running"
    elif t == "prior_lessons_loaded":
        run.prior_lessons = [Lesson.model_validate(x) for x in (d.get("lessons") or [])]
    elif t == "lessons_learned":
        run.lessons = [Lesson.model_validate(x) for x in (d.get("lessons") or [])]
    elif t == "crowd_assembled":
        for x in d.get("twins") or []:
            tw = Twin.model_validate(x)
            run.twins[tw.id] = tw
    elif t in ("twin_reacted", "feed_round"):
        pass
    elif t == "jev_feasibility":
        run.jev_feasibility = JevFeasibility.model_validate({k: v for k, v in d.items()
                                                             if k in JevFeasibility.model_fields})
    elif t == "jev_scored":
        ad = run.ads.get(d.get("ad_id"))
        if ad:
            ad.fitness.update({k: float(v) for k, v in (d.get("fitness") or {}).items()})
    elif t == "run_forked":
        run.parent_run_id = d.get("parent_run_id")
        run.forked_from_generation = d.get("from_generation")
    elif t == "research_started":
        run.research = ResearchDossier(idea=str(d.get("idea") or run.brief.idea),
                                       provider=d.get("provider") or "synthetic")
        run.status = "researching"
    elif t == "research_source":
        src = Source.model_validate(d["source"])
        r = _research(run)
        r.sources = [x for x in r.sources if x.id != src.id] + [src]
    elif t == "research_finding":
        f = Finding.model_validate(d["finding"])
        r = _research(run)
        r.findings = [x for x in r.findings if x.id != f.id] + [f]
    elif t == "research_competitor":
        c = Competitor.model_validate(d["competitor"])
        r = _research(run)
        r.competitors = [x for x in r.competitors if not (x.name == c.name and x.island == c.island)] + [c]
    elif t == "research_profile":
        p = IslandProfile.model_validate(d["profile"])
        _research(run).islands[p.island] = p
    elif t == "brief_derived":
        if d.get("brief"):
            run.brief = _merge_brief(run, d["brief"])
    elif t == "research_done":
        r = _research(run)
        if d.get("provider"):
            r.provider = d["provider"]
        r.fallback_used = bool(d.get("fallback_used", r.fallback_used))
        r.cached = bool(d.get("cached", r.cached))
        r.credits_used = int(d.get("credits_used") or 0)
        r.cost_usd = float(d.get("cost_usd") or 0.0)
        r.duration_s = float(d.get("duration_s") or 0.0)
    elif t == "research_awaiting_approval":
        run.status = "awaiting_research_approval"
    elif t == "human_drop_finding":
        for f in _research(run).findings:
            if f.id == d.get("finding_id"):
                f.dropped = True
    elif t == "human_approve_research":
        if d.get("brief"):
            run.brief = _merge_brief(run, d["brief"])
        _research(run).approved = True
        run.status = "running"
    elif t == "generation_started":
        g = _gen(run, int(d.get("generation", 0)))
        g.status = "breeding"
        run.current_generation = g.index
        run.status = "running"
    elif t == "ad_born":
        ad = Ad.model_validate(d["ad"])
        run.ads[ad.id] = ad
        g = _gen(run, ad.generation)
        if ad.id not in g.ad_ids:
            g.ad_ids.append(ad.id)
    elif t == "gen_seeded":
        _gen(run, int(d.get("generation", 0))).status = "screening"
    elif t == "ad_killed":
        ad = run.ads.get(d.get("ad_id"))
        if ad:
            ad.status = AdStatus.dead
            ad.killed_by = d.get("killed_by")
            ad.cause_of_death = d.get("cause_of_death")
    elif t == "ad_scored":
        ad = run.ads.get(d.get("ad_id"))
        if ad:
            ad.fitness.update({k: float(v) for k, v in (d.get("fitness") or {}).items()})
            _gen(run, ad.generation).status = "judging"
    elif t == "judging_done":
        g = _gen(run, int(d.get("generation", 0)))
        g.judge_used = d.get("judge") or g.judge_used
        g.fallback_used = bool(g.fallback_used or d.get("fallback_used"))
    elif t == "awaiting_approval":
        _gen(run, int(d.get("generation", 0))).status = "awaiting_approval"
        run.status = "awaiting_approval"
    elif t == "human_veto":
        reason = d.get("reason") or "no reason given"
        # an explicit (possibly empty) lineage list is authoritative; [ad_id] only for old events without it
        ids = d.get("lineage_ad_ids")
        for aid in (ids if isinstance(ids, list) else [d.get("ad_id")]):
            ad = run.ads.get(aid)
            if ad:
                ad.status = AdStatus.vetoed
                ad.killed_by = "human_veto"
                ad.cause_of_death = f"Vetoed by breeder: {reason}"
    elif t == "human_rescue":
        ad = run.ads.get(d.get("ad_id"))
        if ad:
            ad.status = AdStatus.rescued
            ad.killed_by = None
            ad.cause_of_death = None
    elif t == "human_lock_gene":
        gene, value = d.get("gene"), d.get("value")
        if gene:
            if value is None or str(value).strip() == "":  # "" = unlock (same as the TS reducer)
                run.brief.locked_genes.pop(gene, None)
            else:
                run.brief.locked_genes[gene] = str(value)
    elif t == "human_set_pressure":
        if d.get("settings"):
            old_w = run.settings.jev_weight
            run.settings = BreederSettings.model_validate(d["settings"])
            if run.settings.jev_weight != old_w:
                for ad in run.ads.values():
                    c = crowd_fitness(ad.fitness)
                    if ad.generation == run.current_generation and c is not None and "jev" in ad.fitness:
                        ad.fitness["ensemble"] = ensemble_fitness(c, ad.fitness["jev"], run.settings.jev_weight)
    elif t == "human_approve":
        if d.get("generation") is not None:
            _gen(run, int(d["generation"])).status = "approved"
        if run.status == "awaiting_approval":
            run.status = "running"
    elif t == "ad_culled":
        ad = run.ads.get(d.get("ad_id"))
        if ad:
            ad.status = AdStatus.dead
            ad.killed_by = "selection"
            ad.cause_of_death = d.get("cause_of_death")
    elif t == "generation_committed":
        g = _gen(run, int(d.get("generation", 0)))
        g.commits = dict(d.get("commits") or {})
        g.status = "committed"
        if d.get("duration_s") is not None:
            g.duration_s = float(d["duration_s"])
    elif t == "asset_rendered":
        ad = run.ads.get(d.get("ad_id"))
        if ad and d.get("asset"):
            asset = Asset.model_validate(d["asset"])
            ad.assets.append(asset)
            ad.cost_usd += asset.cost_usd
    elif t == "cost_update":
        if d.get("total_usd") is not None:
            run.cost_usd_total = float(d["total_usd"])
    elif t == "finals_started":
        run.finals = Finals.model_validate(d.get("finals") or {})
        run.status = "finals"
    elif t == "finals_imported":
        # Only real (non-simulated) reactions count: a TEST FIXTURE / synthetic paste is kept in the log for
        # display but never becomes fitness.brox or marks brox as imported. Each import replaces the
        # per-ad mean of the previous one (latest import wins).
        by_ad: dict[str, list[tuple[str, float]]] = {}
        for r in d.get("reactions") or []:
            if r.get("simulated"):
                continue
            if r.get("ad_id") in run.ads and r.get("score") is not None:
                by_ad.setdefault(r["ad_id"], []).append((r.get("judge_kind") or "brox", float(r["score"])))
        for aid, items in by_ad.items():
            kinds: dict[str, list[float]] = {}
            for k, s in items:
                kinds.setdefault(k, []).append(s)
            for k, ss in kinds.items():
                run.ads[aid].fitness[k] = sum(ss) / len(ss)
        if by_ad:  # an import that parsed nothing (warnings only) does not count as brox data
            run.finals.brox_imported = True
            run.finals.brox_source = d.get("source") or "manual"
    elif t == "vote_cast":
        run.finals.votes = {k: int(v) for k, v in (d.get("votes") or {}).items()}
    elif t == "run_finished":
        run.status = "finished"
        run.finals.voting_open = False
    elif t == "log":
        if d.get("fatal"):
            run.status = "error"
    elif t == "scripts_generated":
        aid = str(d.get("ad_id") or "")
        if aid:
            run.scripts[aid] = AdScripts(scripts=[VideoScript.model_validate(x) for x in (d.get("scripts") or [])])
    elif t in ("script_scored", "script_selected", "voice_matched", "voiceover_rendered"):
        aid = str(d.get("ad_id") or "")
        if not aid:
            return
        entry = run.scripts.setdefault(aid, AdScripts())
        if t == "script_scored" and d.get("score"):
            sc = ScriptScore.model_validate(d["score"])
            entry.scores[sc.script_id] = sc
        elif t == "script_selected" and d.get("script_id"):
            entry.selected = str(d["script_id"])
            entry.selected_by = "human" if d.get("by") == "human" else "crowd+jev"
            entry.selected_reason = str(d.get("reason") or "")
        elif t == "voice_matched" and d.get("script_id") and d.get("choice"):
            entry.voice[str(d["script_id"])] = VoiceChoice.model_validate(d["choice"])
        elif t == "voiceover_rendered" and d.get("script_id") and d.get("asset"):
            entry.voiceovers[str(d["script_id"])] = Asset.model_validate(d["asset"])
    # predator_verdict, feed_post, selection_done, finals_exported, genebank_query, research_query: no-op


def replay(events: Iterable[Event], run_id: Optional[str] = None) -> Run:
    """Build a Run from an event list (the same thing the frontend does)."""
    events = list(events)
    rid = run_id or (events[0].run_id if events else "run_empty")
    run = Run(id=rid, brief=Brief())
    for ev in events:
        apply_event(run, ev)
    return run
