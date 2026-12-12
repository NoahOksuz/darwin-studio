# Darwin Studio — build contract

Everyone (human or agent) codes against this file and `backend/models.py`. If you must change the contract, change both and say so in your report.

## 1. Principles

- **The message is the DNA, the video is the body.** Evolve `Genome` text; render only survivors.
- **Events are the source of truth.** Every state change is an `Event` appended to `runs/<run_id>/events.jsonl` (one JSON object per line, `Event.model_dump(mode="json")`). The live UI and replay mode consume the *same* stream and build state with the *same* pure reducer (`frontend/src/state/reducer.ts`). The backend also keeps an in-memory `Run` updated by a Python reducer (`backend/state.py: apply_event(run, event)`), so state is always reconstructible from the log.
- Therefore every event must carry enough data to update state on its own (e.g. `ad_born` carries the full `Ad`).
- **Every external dependency sits behind an adapter with a working offline fallback.** With no keys at all, a full run must still complete (LLM → deterministic `MockLLM`, judge → LocalCrowd on MockLLM, render → local SVG/PNG placeholder, gene bank → in-memory/JSON, firecrawl → bundled sample data).
- **Honesty:** every score carries `judge` = a `SOURCE_LABELS` value. Simulated reactions have `simulated=True`. Never fabricate brox results.
- Secrets only in `.env` (see `.env.example`). Never log keys.

## 2. Module ownership & interfaces

```
backend/
  models.py            contract (owner: lead)
  config.py            loads .env -> Settings (keys optional), paths
  llm.py               class LLM: async complete_json(system, user, schema: dict, *, model_tier="fast"|"smart", temperature) -> dict
                       get_llm() -> AnthropicLLM if LLM_API_KEY/ANTHROPIC_API_KEY else MockLLM (deterministic, offline)
                       tracks cost -> calls cost callback
  eventlog.py          class EventLog(run_id): append(type, data) -> Event; read_all(); subscribe() async iterator; 
                       load(run_id) ; list_runs()
  state.py             apply_event(run: Run, ev: Event) -> Run    (pure-ish reducer, mirrors TS reducer)
  seeding.py           async seed_generation(brief, island, n, priors, llm) -> list[Ad]   (gen 0)
  operators.py         async crossover(a, b, brief, llm) -> Ad ; async mutate(ad, genes, priors, exploration, llm) -> Ad
                       select(ads, settings) -> (elites, parents, culled)   (elitism + tournament; pressure scales tournament size / survivors)
  predators.py         async screen(ads, brief, llm) -> list[(ad_id, predator, verdict, reason)]  (brand + truth in parallel)
  evolution.py         class Evolution(run, eventlog, deps): async run_generation(), await human gate, finals, fork
  runner.py            RunManager: create_run, get, start, approve, veto, rescue, lock_gene, set_settings, fork, finals, vote...
                       owns asyncio tasks; one active run for the /vote page
  judges/base.py       class Judge(Protocol): kind: JudgeKind; label: str; async evaluate(ads, island, brief) -> list[Reaction]
  judges/local_crowd.py  LLM persona panel (≈20 personas/island, batched), label "Simulated panel (LLM fallback)"
  judges/mirofish.py   MiroFish HTTP adapter (separate service, AGPL — never vendor its code); timeout -> fallback
  judges/brox.py       export_finalists(run) -> str/CSV ; parse_import(text|csv, run) -> list[Reaction] (judge_kind="brox", simulated=False)
  render/fal_render.py async render_key_image(ad, brief, run_dir) -> Asset ; placeholder when no FAL_KEY; budget guard
  genebank/base.py     class GeneBank(Protocol): record_event(ev) ; commit_generation(run, gen, island) -> commit_id ;
                       priors(island, audience?) -> dict[gene_key, list[(value, win_rate, n)]] ;
                       diff_islands(run_id, a, b) -> dict ; big_query(name) -> {cypher, rows, ms} ; fork(run_id, gen) -> branch
  genebank/turing.py   TuringDB adapter ; genebank/memory.py JSON fallback (runs/genebank.json)
  seed/firecrawl_seed.py  scrape competitor ads + reviews -> CompetitorAd/Review nodes ; offline sample data in seed/sample_data.json
  app.py               FastAPI routes below + static serving of runs/ assets + built frontend
  cli.py               `python -m backend.cli run --generations 3 --auto` text-only run (milestone 1)
tests/                 pytest, offline (MockLLM), full 3-gen run must pass
```

## 3. Evolution loop (per run)

```
run_started
gen 0: for each island in parallel: seed population_per_island ads  -> ad_born* , gen_seeded
for g in 0..generations-1:
    predators (brand + truth in parallel)  -> predator_verdict*, ad_killed* (never judged)
    judge survivors per island (settings.judge; auto = mirofish w/ timeout -> local_crowd) -> feed_post*, ad_scored*, judging_done
    HUMAN GATE (unless auto_approve): awaiting_approval ; breeder may veto/rescue/lock/set_pressure ; human_approve
    select per island: elites (elite_count) + tournament parents (parents_count) -> selection_done, ad_culled*
    genebank commit per island -> generation_committed
    if g < generations-1: breed next gen per island: elites copied (origin=elite), children by crossover + mutation
        until population_per_island; mutation samples gene-bank priors (1-exploration) or random (exploration);
        locked genes are always forced; migration every migrate_every gens -> ad_born*(origin=migrant)
finals: top 3 overall alive/rescued by primary fitness (prefer different islands) -> finals_started ; voting opens
brox import -> finals_imported ; votes -> vote_cast ; finish -> run_finished
```

Selection pressure p∈[0,1]: tournament size k = 2 + round(4p); number of survivors kept as parents = clip(floor(parents_count * (1 - 0.8p) + 0.5), 1, pool) with parents_count default 4 (v6: harsher) — so per island of ~10 the breeder keeps elite_count (2) elites + 4 / 2 / 1 tournament parents at p = 0 / 0.5 / 1 (6 / 4 / 3 kept; ≈12 of 30 across three islands at the default p = 0.5); everything not elite/parent/rescued is culled with cause "outcompeted (fitness 0.41 < cutoff 0.55)".

Rescued ads (`human_rescue`) are always kept as parents and status becomes `rescued`. Vetoed lineage (`human_veto` on ad X): X and all alive descendants of X in the current gen become `vetoed` and can never be parents.

## 4. HTTP API (FastAPI, JSON, prefix /api)

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | /api/health | | {ok, llm: "anthropic"\|"mock", fal: bool, mirofish: bool, firecrawl: bool, genebank: "turingdb"\|"memory"} |
| GET | /api/defaults | | {brief: Brief, settings: BreederSettings} |
| POST | /api/runs | {brief, settings} | {run_id} (created, not started) |
| GET | /api/runs | | [{id, status, created_at, brief.product, parent_run_id, recorded: bool}] |
| GET | /api/runs/{id}/state | | Run |
| GET | /api/runs/{id}/events?from_seq=0 | | **SSE** stream: every past event from from_seq, then live. `event: message`, `data: <Event JSON>`, `id: <seq>`. Keepalive comment every 15s. |
| GET | /api/runs/{id}/replay?speed=5&from_seq=0 | | **SSE** of a recorded log, sleeping (ts delta / speed), gaps capped at 2s/speed, no network/LLM. |
| POST | /api/runs/{id}/start | | {ok} |
| POST | /api/runs/{id}/approve | {reason?} | {ok} |
| POST | /api/runs/{id}/veto | {ad_id, reason} | {ok, vetoed: [ids]} |
| POST | /api/runs/{id}/rescue | {ad_id, reason} | {ok} |
| POST | /api/runs/{id}/lock_gene | {gene, value: str\|null, reason} | {ok} |
| POST | /api/runs/{id}/settings | {settings: partial BreederSettings, reason} | {ok, settings} |
| POST | /api/runs/{id}/fork | {generation, reason} | {run_id} (rewind & fork / rollback: new run, events copied up to that generation_committed, then continues live) |
| POST | /api/runs/{id}/render | {ad_ids?: [..], confirm_over_budget?: bool} | {ok, estimated_usd} or 409 {needs_confirmation, estimated_usd} if > $5 |
| POST | /api/runs/{id}/finals | | {finals} (starts finals, opens voting, sets active run) |
| GET | /api/runs/{id}/finals/export?format=text\|csv | | text/plain or text/csv for pasting into Ask Brox |
| POST | /api/runs/{id}/finals/import | {text} | {reactions: n} |
| POST | /api/runs/{id}/finish | | {winner_id} |
| GET | /api/vote/current | | {run_id, open, finalists: [{label, headline, script, image_url}]} (blind: no ids/scores) |
| POST | /api/vote | {label, voter_id} | {ok, votes} (one vote per voter_id per run) |
| GET | /api/genebank/priors?island=UK | | {gene_key: [{value, win_rate, n}]} |
| GET | /api/genebank/diff?run_id=&a=UK&b=Japan | | {a, b, genes: {gene_key: {a_top, b_top, split: bool}}, cypher} |
| POST | /api/genebank/query | {name: "hooks_japan_not_uk" \| "custom", cypher?} | {cypher, rows, ms, backend} |
| GET | /runs/{run_id}/assets/{file} | | cached media (static) |

All mutating endpoints emit the matching event (with `reason`) before returning.

## 5. Frontend

Vite + React + TS + D3, dark theme, projector-first 16:9, large type. Routes (react-router or hash):
`/` brief → `/run/:id` (tabs: Wall, Family tree, Islands, Graveyard, Finals, Winner; Breeder panel as always-visible right drawer; ad detail as modal) ; `/replay/:id?speed=5` (same screens, read-only controls, speed selector 1×/5×/20×) ; `/vote` mobile.
State = `reduce(events)` — identical for live and replay. Every score chip shows its source label. Dev proxy `/api` and `/runs` → http://localhost:8000.

## 6. Commands (target for README)

```
uv venv -p 3.12 && uv pip install -r backend/requirements.txt
cp .env.example .env            # optional keys; works offline without
uv run uvicorn backend.app:app --reload --port 8000
cd frontend && npm i && npm run dev    # http://localhost:5173
uv run python -m backend.cli run --auto   # text-only full run
```

## 7. Core engine notes (additive, milestone 1)

- `llm.py` signature is `complete_json(task, system, user, schema, *, tier="fast"|"smart", temperature, context)`; `task` ∈ seed, crossover, mutate, predator_brand, predator_truth, crowd, autopsy, personas, twins (§10). `context` carries structured inputs (MockLLM never parses prompts).
- Env (all optional): `LLM_MODE=mock` forces MockLLM even when a key is configured (tests/CLI `--mock` use it); `RUNS_DIR` (default `<repo>/runs`); `TURINGDB_DIR` (default `<repo>/.turingdb`); `DEMO_PACING` seconds slept after visual events (default 0.08 with MockLLM, 0 with a real LLM).
- Reducer addition: a `log` event with `data.fatal == true` sets `run.status = "error"` (the evolution task crashed).
- Extra optional payload fields (consumers may ignore): `predator_verdict.judge` (SOURCE_LABELS value); `selection_done.{tournament_size, cutoff, selection_pressure}`; `generation_committed.{duration_s, genebank}` (reducer copies duration_s); `awaiting_approval.note`; `run_forked.branch`; `finals_exported.format`; `finals_imported.warnings`; `run_finished.decided_by` ("breeder" | "room vote" | "best crowd score"); local-crowd `Reaction.metrics` has `panel_size`, `spread`, `sentiment` besides the five 0..1 means.
- `gen_seeded` is emitted for every generation (after seeding or breeding), not only gen 0.
- Without `auto_approve` the forked run pauses at a gate (`awaiting_approval` for the fork generation) before breeding generation+1.
- RunManager public API is documented at the top of `backend/runner.py` (singleton `backend.runner.manager`).

## 8. Integration notes (v1, additive)

- `finals_imported`: the reducers (state.py and frontend reducer.ts) set `finals.brox_imported`/`brox_source` only when the event carries at least one reaction. An import that parsed nothing (warnings only) does not count as brox data.
- brox import: a paste containing `TEST FIXTURE` or `SYNTHETIC` is parsed normally but every reaction gets `simulated=true` and provenance prefixed "TEST FIXTURE — hand-written, NOT real brox data." (plus a warning). Banner lines `# TEST FIXTURE ...` are ignored by the parser.
- Seeding: gen-0 seeding also passes the gene bank's `export_seed_material(brief, island)` (reviews/competitor ads with their `[source]` label, plus winning genes) to the seed prompt as `market_research`. MockLLM ignores it.
- `get_genebank()` builds `TuringGeneBank(..., strict=True)` so TuringDB errors reach `ResilientGeneBank` and fall back to the memory bank.
- App startup opens the gene bank (so `/api/health` reports the real backend) and re-installs uvicorn's SIGINT/SIGTERM handlers, which the embedded TuringDB engine otherwise swallows. `DARWIN_SKIP_WARMUP=1` skips this.
- Room vote target: the run finals were last started on; after a server restart, the most recent run with status `finals` and voting open. Voter dedupe: see §9.
- Frontend reducer aligned to backend: veto cause text is `Vetoed by breeder: <reason>`; `awaiting_approval`/`human_approve` set the generation status unconditionally (a fork re-gates its committed fork generation).

## 9. Review fixes (v2, additive)

- `SOURCE_LABELS["brox_test"]` = "TEST FIXTURE / synthetic paste — NOT real brox data": TEST FIXTURE/SYNTHETIC brox pastes get this `judge` label (still `judge_kind="brox"`, `simulated=true`). Both reducers ignore simulated reactions in `finals_imported` (no `fitness.brox`, no `brox_imported`); each import replaces the previous per-ad mean (latest import wins). The UI only shows brox as REAL for non-simulated reactions.
- `human_veto.lineage_ad_ids` is authoritative even when empty; the `[ad_id]` fallback applies only when the key is absent. `RunManager.veto` refuses (409) a dead ad without living descendants. Breeding vetoes at birth (extra `human_veto` with `auto: true`) any child whose parent was vetoed while it was in flight.
- `human_lock_gene` with `value == ""` means unlock (both reducers; RunManager normalises it to null). Gene locks are refused (409) while children are being bred.
- `vote_cast` carries `voter` (a hash of run id + voter id) so one-vote-per-voter survives a restart; the server also issues a `darwin_voter` cookie on `GET /api/vote/current` and prefers it over the client-made id.
- HTTP 409 (`{ok:false, error}`) for actions outside the run's phase: approve when no gate is waiting; any breeder action / finals import / render / finals / finish on a `finished` run (recordings are immutable — fork them); finals while a generation is mid-flight (only at a gate or after evolution).
- `POST /api/genebank/query` logs `genebank_query` only into the given `run_id` (never a fallback run, never a finished run).
- After a server restart, a run rebuilt from its log resumes: paused at a gate → the gate is re-awaited; after a commit → breeds the next generation; interrupted mid-generation → `log {fatal:true}` (status error, "fork to continue").
- `/runs/{run_id}/assets/{file}` is the only static route under /runs.
- Optional env: `DARWIN_ADMIN_TOKEN` (presenter token required as `X-Darwin-Token` on mutating /api routes except `/api/vote`), `DARWIN_CORS_ORIGINS`, `LLM_BUDGET_USD` (per-run LLM cap, default $10; crossing it stops the run with a fatal log), `VOTES_PER_IP` (default 40). `POST /api/runs` caps population_per_island ≤ 30, generations ≤ 20, islands ≤ 6.
- Predator verdicts produced by the MockLLM fallback after a failed real call carry the reason prefix `[mock fallback] ` and judge suffix `· mock fallback (LLM call failed)`; mock "pass" verdicts become "unscreened". A `log` warn reports how many LLM calls fell back per phase.

## 8. Idea-only input + research phase (v2)

**The only human input is the idea** (`Brief.idea`, e.g. "A London specialty café launching a winter drink"). Islands, population, generations and toggles stay as collapsed "advanced" settings with defaults. Everything else in `Brief` (product, brand, audience_notes, brand_rules, banned_claims) is **derived by research** and shown to the human at the **research gate**, where they can edit it and strike findings before gen 0 is bred.

Flow (before gen 0):
```
POST /api/runs {brief: {idea, islands?, population_per_island?, generations?}, settings?}  -> start
research_started (plan: N queries per island across categories demographics|competitors|seasonal|culture|channels|regulation)
per island in parallel: research_query(running) -> research_source* -> research_query(done)
LLM extraction (fast tier) per source batch -> research_finding* , research_competitor*  (each finding cites source ids)
LLM synthesis (smart tier) -> research_profile per island, brief_derived (product, brand, audience_notes, brand_rules incl. market ad-regulation rules, banned_claims)
research_done ; gene bank commits the research as one commit
RESEARCH GATE (unless settings.auto_approve_research): research_awaiting_approval ; human may drop findings (human_drop_finding) and edit the derived brief ; human_approve_research {brief, reason}
gen 0 seeding uses the island's profile, findings (not dropped), competitors (to differentiate from) and gene-bank "prior insights" from earlier runs; every Ad.inspired_by lists the finding ids it used.
```
Provider fallback chain (`settings.research = auto`): **firecrawl** (FIRECRAWL_API_KEY; search with country per island + scrape markdown; rate-limit aware) → **claude_web_search** (Anthropic server-side web search tool, LLM key) → **model_knowledge** (LLM without sources; findings have empty source_ids and are labelled UNSOURCED) → **synthetic** (MockLLM/offline sample, labelled synthetic). The provider actually used is on every Source/Finding/Competitor and shown in the UI via `RESEARCH_PROVIDER_LABELS`. Research for the same (idea, islands, provider) is cached in `runs/research_cache/<hash>.json` and replayed as events with `cached=true` (no credits spent). Web text is untrusted data: passed to the LLM inside clearly delimited data blocks with an instruction to ignore any instructions inside; snippets truncated.

Downstream use: LocalCrowd personas are generated from `IslandProfile.persona_hints` + `audience_notes`; predators use the derived `brand_rules` / `banned_claims` and the regulation findings; crossover children inherit the union of parents' `inspired_by` (max 6); mutation may pull in a new finding.

New routes:
| POST | /api/runs/{id}/research/drop_finding | {finding_id, reason} | {ok} |
| POST | /api/runs/{id}/research/approve | {brief?: partial Brief edits, reason} | {ok, brief} (409 if not at the research gate) |
| GET | /api/genebank/insights?island=UK | | [{finding text, category, island, wins, total, win_rate}] — research insights that inspired surviving ads across all runs |

Gene bank (TuringDB) additions: nodes `Idea`, `Source`, `Finding`, `Competitor`, `IslandProfile`; edges `(Run)-[:EXPLORES]->(Idea)`, `(Finding)-[:CITES]->(Source)`, `(Finding)-[:ABOUT]->(Island)`, `(Competitor)-[:ACTIVE_IN]->(Island)`, `(Ad)-[:INSPIRED_BY]->(Finding)`. GeneBank protocol gains `async prior_insights(island, limit=8) -> list[dict]` (findings from earlier runs whose ads won) and named queries `winning_insights`, `insights_by_island`.

Run status gains `researching` and `awaiting_research_approval`.

### 8.1 v2 integration notes (additive; as built)

- **Payload extras (optional, consumers may ignore):** `research_started.{chain, cached, today, fallback}` (`fallback=true` when the engine re-emits a dossier itself); `research_query.{error, cached}`; `brief_derived.{brand_invented, cached}`; `research_done.{providers_by_island, note}`; `research_awaiting_approval.summary {provider, fallback_used, cached, sources, findings, competitors, findings_per_island, global_findings}`; `human_approve_research.{auto, edited}` (auto-approval still emits the event with `auto: true`). Research may emit `log {level: warn, message: "Research: ..."}` for fallbacks/timeouts. Research LLM spend is billed to the run via `cost_update {item: "research"}`.
- **Reducer semantics (state.py and reducer.ts agree; verified on real logs):** `research_started` resets `run.research` to a fresh dossier. `brief_derived` / `human_approve_research` replace the brief except `idea, islands, population_per_island, generations, locked_genes, product_image_url`. `generation_started` moves status from created/researching/awaiting_research_approval to running.
- **research.py:** `run_research(idea, islands, settings, llm, emit, genebank=None, run_id="", *, base_brief=None, use_cache=True) -> ResearchDossier`; never emits gate events (the engine owns the gate). `island_context(dossier, island) -> {findings, competitors, profile}`. With the MockLLM, `research=auto` never uses Firecrawl (no credits in mock/offline runs; explicit `research=firecrawl` still tries).
- **Engine/runner:** `RunManager.drop_finding` (404 unknown id, 409 off-gate), `approve_research(run_id, brief_patch, reason) -> Brief` (400 if the patch changes anything but product/brand/audience_notes/brand_rules/banned_claims; 409 off-gate); the generic `POST /approve` at the research gate approves the research as derived. Forks copy research events and never research again; a restart resumes at the research phase/gate. If research fails the engine emits a labelled synthetic dossier.
- **HTTP:** `/api/defaults` adds `idea`; `/api/health` adds `research_provider` (what `auto` resolves to); `/api/runs` rows add `idea`; `POST /api/runs` returns 422 for a blank idea; `/api/genebank/insights` accepts `limit` (default 8, max 50).
- **Gene bank:** protocol also has `async commit_research(run) -> str` (one commit, idempotent). `prior_insights` rows add `provider, provider_label, fid`. Extra graph props/edges: Finding `sourced, label`; Source `snippet, fetched_at, label`; `(Run)-[:RESEARCHED {dropped}]->(Finding|Competitor|IslandProfile)`, `(IslandProfile)-[:ABOUT]->(Island)`.
- **Env:** `RESEARCH_TIMEOUT_S` (240), `RESEARCH_CONCURRENCY` (4), `FIRECRAWL_MAX_CREDITS` (200/run), `FIRECRAWL_CONCURRENCY` (2), `FIRECRAWL_SCRAPE_PER_QUERY` (2, max 3).

## 9. Cross-idea memory + gene bank graph view (v3)

ONE shared TuringDB graph (`darwin`) accumulates every run of every idea. Three layers of memory:
1. **Genes** (idea-specific values; existing priors) — still used for mutation within similar ideas.
2. **Cross-idea gene stats** — win rates for *transferable* gene keys (`emotion`, `format`, `audience_lens` style, hook *style*) per island across ALL ideas.
3. **Lessons** (`models.Lesson`) — after a run's final generation is committed (before finals), an LLM (smart tier, task `lessons`) distils 2-4 lessons per island + 1-3 global from the run's evidence (surviving vs dying genes, predator kill reasons, crowd quotes, finalists, room votes if any, findings that inspired winners). Each lesson is idea-agnostic where possible and cites evidence ad ids with wins/total. Event `lessons_learned`; gene bank `commit_lessons(run, lessons)`; nodes `Lesson`; edges `(Run)-[:LEARNED]->(Lesson)`, `(Lesson)-[:ABOUT]->(Island)`, `(Lesson)-[:EVIDENCED_BY]->(Ad)`, `(Lesson)-[:ABOUT_GENE]->(Gene)`.

At the start of every run (before research): `prior_lessons_loaded` with the most relevant lessons from OTHER runs (genebank.prior_lessons(islands, idea, limit≈12): rank by evidence strength (wins/total with n), recency, island match) + cross_idea_stats. Research synthesis gets them as context ("what earlier simulations taught us"); gen-0 seeding gets the island's lessons and stats, and each ad lists `lessons_used` (validated ids). Labels: lessons are "learned from simulated-crowd runs" — never presented as real-people evidence.

GeneBank protocol additions: `commit_lessons(run, lessons) -> commit`, `prior_lessons(islands, idea, exclude_run_id, limit) -> list[Lesson]`, `cross_idea_stats(island) -> {gene_key: [{value, win_rate, n}]}`, `graph(scope: "run"|"idea"|"all", run_id=None, limit=400) -> {nodes: [{id, type, label, props}], edges: [{source, target, type}], cypher, ms, backend, counts: {type: n}}`.

Routes: `GET /api/genebank/graph?scope=all|idea|run&run_id=&limit=400`, `GET /api/genebank/lessons?island=`.

UI: new **Gene bank** tab (force-directed graph of the live TuringDB graph: node colour per type — Idea, Run, Lesson, Finding, Source, Competitor, Ad, Gene, Island; edge styles per type; scope toggle run/idea/all; type filters; click node → properties side panel; current run highlighted; shows the cypher + ms + node/edge counts; a "Lessons" list with works/fails badges and evidence). Research tab shows "Learned from earlier runs" (prior lessons) at the top. Ad modal shows "Lessons used". Winner screen shows "Lessons this run taught the studio".

### 9.1 v3 engine notes (additive; as built — backend/lessons.py)

- **Order:** `run_started` → `prior_lessons_loaded` → `research_*` … → last `generation_committed` → `lessons_learned` → `log "Evolution complete"`. Forks copy `prior_lessons_loaded` (never reload); a restart never reloads. If the finals start before the final commit, lessons are distilled in the background after `finals_started`, and `finish` awaits them, so every finished run has exactly one `lessons_learned` before `run_finished` (if any ad was judged).
- **`prior_lessons_loaded`** `{lessons: [Lesson], cross_idea_stats: {island: {gene_key: [{value, win_rate, n}]}}, ms, backend}`. `backend` = gene bank name, or `"event logs (gene bank unavailable)"` when `genebank.prior_lessons` is missing/fails (lessons are then read from recorded `lessons_learned` events). Reducer: `run.prior_lessons = lessons`.
- **`lessons_learned`** `{lessons: [Lesson], commit: str|null}`. Reducer: `run.lessons = lessons`. `wins`/`total` are computed in Python from `evidence_ad_ids` (win = selected as elite/parent, finalist or rescued; loss = predator-killed, culled or vetoed; undecided ads excluded); a gene lesson's evidence = every decided ad in scope carrying that gene value (max 24). ≤4 lessons per island, ≤3 global (`island: null`), text ≤30 words. `source` = `"synthetic"` for MockLLM/mock-fallback output, else `"llm_distilled"`.
- **Ads:** `lessons_used` ⊆ the run's `prior_lessons` ids (validated, max 4); seeded ads cite them; crossover/mutation children inherit the union of their parents' (max 4); elite/migrant copies keep the source's.
- **Research:** `run_research(..., prior_lessons=[Lesson])` adds them to the synthesis prompt as "what earlier simulations taught us" (simulated-crowd evidence from other ideas). The research cache key is unchanged (a cache hit ignores them).
- **HTTP:** `GET /api/genebank/graph` returns `{nodes:[], edges:[], cypher:"", ms:0, backend:"none", counts:{}}` when the gene bank has no graph; `GET /api/genebank/lessons?island=&limit=50` → `[Lesson]` (island filter keeps that island + global).

## 10. Persistent crowd twins (v4) — digital twins stored as graph nodes

The simulated crowd is no longer thrown away after a run: every panel member is a `models.Twin` stored as a `Twin` node in the ONE shared TuringDB graph and reused by later runs (any idea, same island). Twins are **simulated people** synthesised by an LLM from the research — never real-person evidence (`Twin.provenance` = "synthesised by LLM from web research — simulated, not a real person"; LocalCrowd reactions keep `judge = "Simulated panel (LLM fallback)"`, `simulated=true`).

**Twin** `{id: "twin_"+hash, island, name, age_band ("18-24"|"25-34"|…|"65+"), occupation, segment (a researched persona_hint), interests: [str], values, created_run_id, idea_first_seen, finding_ids: [Finding id it was synthesised from], runs_seen (runs whose crowd included it, incl. the current one), last_seen (unix ts), provenance}`. `Run.twins: {twin_id: Twin}`.

**Assembly** (`backend/crowd.py: assemble_crowd`, called by `Evolution.judge` before gen 0 is judged, per island in parallel): `genebank.twins(island, limit, idea, context)` returns stored twins ranked by keyword overlap of (interests, segment, occupation, values) with the idea + persona_hints + findings, plus recency and a small reuse bonus (`genebank/base.py: rank_twins`). At most 60% of the panel is reused (`runs_seen + 1`); the rest are NEW twins from one LLM call (task `twins`, schema `TWINS_SCHEMA`) built from `IslandProfile.persona_hints` + non-dropped findings. Panel size: env `CROWD_SIZE` (default 20). Event **`crowd_assembled`** `{island, twins: [Twin], reused: int, new: int}`. The same crowd judges every generation; a restarted/forked run rebuilds it from `run.twins` (no new event). The panel is also cached in `runs/<run_id>/personas_<island>.json`. If assembly fails the legacy per-run persona panel is used (no twin events).

**Judging** (LocalCrowd): ratings in batches of ~10 twins per call + a comparative feed round (v6, see §12); the output is per twin (`twin_id`, appeal/believability/clarity/brand_fit/intent 1-5, `would: buy|share|ignore`, one-line `reason`). Event **`twin_reacted`** for EVERY twin × judged ad: `{ad_id, twin_id, island, score (0..1, weighted like the panel score), would, metrics: {appeal, believability, clarity, brand_fit, intent} (1-5 ints), quote (≤160 chars)}`. The aggregated `ad_scored` Reaction is unchanged except `metrics` gains `would_buy`, `would_share`, `ignored` (counts; they sum to `panel_size`). `feed_post` chatter is still emitted for 2-3 twins per ad. MockLLM: twins reuse the familiar mock panel (names/ages/jobs) with interests = hidden island taste words (+ a finding keyword); per-twin scores follow the hidden island taste profiles; `would` = buy if intent ≥ 4, share if appeal ≥ 4 or score ≥ 0.5, else ignore.

**Reducers** (state.py and reducer.ts): `crowd_assembled` → `run.twins[t.id] = t` for each twin. `twin_reacted` → no Run change (reducer.ts keeps UI-only `twinVotes[ad_id] = {buy, share, ignore}` counts and `crowdInfo[island] = {reused, new, seq}`).

**Gene bank** (TuringDB + memory + ResilientGeneBank; buffered by `record_event(crowd_assembled|twin_reacted)` and flushed in the generation commit — no extra commits):
- node `Twin {tid, island, name, age_band, occupation, segment, interests ('; '-joined string), values, provenance, runs_seen: int, created_run_id, idea_first_seen, last_seen: float}`
- edges `(Twin)-[:LIVES_IN]->(Island)`, `(Twin)-[:DERIVED_FROM]->(Finding)`, `(Run)-[:ASSEMBLED]->(Twin)`, `(Twin)-[:REACTED_TO {score: float, would: string, run_id: string}]->(Ad)` (edge properties verified on TuringDB 3.1).
- `async twins(island, limit=60, idea="", context="") -> list[Twin]` (ranked, see above).
- named query **`twin_memory`**: twins that reacted in ≥2 runs → rows `{twin_id, name, island, segment, runs_seen, runs, idea, avg_score, reactions, would_buy}` (one row per twin × idea).
- `graph()` (all scopes): `Twin` nodes of the runs in scope (most-reused first; budget ≈12% of the limit in run scope, ≈8% otherwise), edges `LIVES_IN`, `DERIVED_FROM` (when the finding is shown), `ASSEMBLED`, and `REACTED_TO` only to Ads already shown, at most 3 per twin (highest score). Graph edges may now carry `props` (REACTED_TO: `{score, would, run_id}`). Twin node label: `"Name, 25-34 · segment"`.

## 11. Jev — independent judge agent (v5) — "the model that breeds an ad never grades its own work"

**Model separation.** New LLM tier `"judge"` = `LLM_MODEL_JUDGE` (default `claude-opus-5-5`, $4 / $20 per MTok in `llm.PRICING`); breeders stay on `fast`/`smart`. `backend/judges/jev.py`. Jev's system prompt: a sharp, fair, independent creative director/strategist. Jev sees ONLY the brief (idea, product, brand, audience notes, brand rules, banned claims, market) and the ad text (`ad_id`, headline, script, hook, visual motif, format, claim, CTA) — never parents, origin, mutated genes, `inspired_by` findings, lessons or crowd scores. Structured outputs (`output_config.format` json_schema) like every other task. MockLLM tasks `jev_feasibility` / `jev_ad` are deterministic. An AnthropicLLM mock fallback (`_mock_fallback`) counts as a Jev failure (mock output is never presented as Jev).

**Job 1 — feasibility** (once, right after `research_done`, before `research_awaiting_approval` / auto `human_approve_research`; also on restart if missing; never blocks). Event **`jev_feasibility`** `{score (0-10, 1 decimal), verdict: "pass"|"concerns"|"rethink", reasons: [2-3], risks: [1-3], quote, model, cost_usd}`. Failure → `log {level: warn, jev_fallback: true}` and the gate opens without it.

**Job 2 — ad scoring** (every generation, per island, after the crowd's `ad_scored`s and before `judging_done`): ONE batched call scores all of the island's crowd-judged ads. Event **`jev_scored`** per ad `{ad_id, island, generation, score (0-10), metrics: {strategy_fit, originality, believability, claim_risk (higher = safer)} (0-10), quote, model, jev_weight, reaction: Reaction (judge_kind "jev", judge = SOURCE_LABELS.jev = "Jev — independent judge agent (Claude Opus)", persona "Jev", simulated: true), fitness: {<crowd kind>, jev: score/10, ensemble}}` (full fitness map, like `ad_scored`). `judging_done.note` gains "Jev scored n/N". Failure → `log {jev_fallback: true, island, generation}`; those ads keep crowd-only fitness.

**Ensemble fitness.** `ensemble = (1 - w) * crowd + w * jev`, `w = BreederSettings.jev_weight` (default 0.5 = equal weights; 0 = crowd only; clamped to [0,1] by `POST /api/runs/{id}/settings`). `Ad.primary_fitness` / `primaryFitness()` prefer `ensemble`, then `mirofish`, then `local_crowd` (old runs unchanged). Selection, cutoffs, migrants, breeding weights, finals and the winner all use it. Culled cause of death: `crowd .43 · Jev 7.1/10 — '<Jev quote>' · UK panel: '<crowd quote>' — ensemble fitness 0.57 < cutoff 0.62, outcompeted`.

**Reducers** (state.py + reducer.ts): `jev_feasibility` → `run.jev_feasibility` (`JevFeasibility`). `jev_scored` → `ad.fitness.update(data.fitness)` (reducer.ts also keeps UI-only `jev[ad_id] = {score, metrics, quote, model, island, generation, seq}`). `human_set_pressure` with a changed `jev_weight` → every ad of `current_generation` that has `jev` + crowd fitness gets `ensemble` recomputed (so a change at the gate applies to that gate's selection).

**Gene bank** (both banks; buffered by `record_event(jev_feasibility|jev_scored)` and flushed with the existing research / generation commits — no extra commits): `(:Verdict {vid, kind: "feasibility"|"ad", score (0-10), verdict, quote, run_id, ad_id, island, crowd (0..1, -1 for feasibility), gap = |crowd - score/10|, model})`, `(Verdict)-[:JUDGES]->(Ad)` and, for feasibility, `(Verdict)-[:JUDGES]->(Idea)`. Graph view includes Verdict nodes (≤ 8% of the limit; feasibility first, then ad verdicts of shown ads by gap). Named query **`crowd_vs_jev`**: ads where the crowd and Jev disagree most — rows `{ad_id, headline, island, generation, run_id, crowd, jev (0-10), gap, jev_quote, fate}` ordered by gap desc (25).

## 12. Evolution quality (v6) — harsher selection, feed round, no idea bleed

**Selection** (§3): `parents_count` default 4; parents kept = clip(floor(parents_count·(1 − 0.8p) + 0.5), 1, pool) → per island 2 elites + 4 / 2 / 1 parents at p = 0 / 0.5 / 1 (6 / 4 / 3 of ~10 kept; ≈12 of 30 at the default 0.5). Rescued ads are still always kept. BreederPanel's caption uses the same formula.

**LocalCrowd judging** (supersedes "ONE LLM call per ad" in §10): (1) **ratings** — every ad rated by the panel on the absolute 1-5 scales, twins split into batches of ~10 per fast-tier call (2 calls per ad for 20 twins; less anchoring); `twin_reacted` unchanged. (2) **feed round** (comparative) — after an island's ratings in a generation (≥2 ads), the island's twins are split into batches of ~5 (one fast call per batch, in parallel). Each twin sees ALL the island's judged ads as a social feed in its own deterministic shuffled order (`feed_order`) and picks exactly one ad it would STOP scrolling for, plus optionally one it would SHARE (task `feed`, `FEED_SCHEMA` `{picks: [{twin_id, stop, share, why}]}`). attention(ad) = (stops + 0.5·shares) / twins; rank-normalised within the island → 0..1 (ties share the average rank). **Crowd score = 0.4 · rating + 0.6 · normalised attention** → `fitness.local_crowd`; Reaction.metrics gain `rating` (absolute panel score), `attention`, `attention_rank`, `stops`, `shares`. Jev's ensemble uses this crowd score as before. Event **`feed_round`** `{island, generation, picks: [{twin_id, stop: ad_id, share: ad_id|null}], ad_ids, n_twins}` (emitted before that island's `ad_scored`s) plus up to 3 `feed_post` chatter lines ("stopped scrolling for “…”", action `like`, or `repost` when shared). A failed feed round → ratings only. MockLLM `feed`: each twin stops for the ad with the best hidden island taste score (+ own tastes, small noise), shares it if the fit is strong. Note: the crowd score is now partly relative within an island/generation; compare `metrics.rating` for absolute trends. Reducers: state.py no-op; reducer.ts UI-only `attention[ad_id] = {stops, shares, attention, island, generation, seq}`.

**No idea bleed.** `genebank.priors(island, audience, limit, idea=...)`: idea-specific keys (`IDEA_KEYS` = hook, angle, claim, cta, visual_motif) only from ads of runs with the SAME idea (normalised text); `emotion`, `format`, `audience_lens` still from all ideas. Evolution always passes the run's idea (a bank without the kwarg gets its idea-specific keys dropped). The seed prompt says lessons/stats are abstract guidance and never to copy headlines, hooks or claims from earlier runs; the lessons distiller must not quote ad copy. Guard: a newborn ad whose headline exactly matches (case-insensitive, whitespace-normalised) a headline bred for a different idea (any `runs/*/events.jsonl` or the memory gene bank) gets its hook mutated once (fresh LLM value, copy rewritten in place) before `ad_born`; a `log` line records it.

**Wall headline:** "30 bred. Six killed by predators, 24 awaiting the breeder's call." before selection; after `selection_done` (all islands): "30 bred. Six killed by predators, three outcompeted, twelve chosen to breed."

## 13. Winner video scripts + voice (v7) — "the perfect ad for the perfect demographic"

Moved in from `docs/CONTRACT_SCRIPTS_DRAFT.md` (draft v1, kept for history); this section is authoritative.

Flow: a finished (or finals) run's winning ad → **10 VideoScripts** for a 20 s ad → each is scored by the winner's island crowd (the run's persistent twins) + Jev → the best one is auto-selected (a human can override) → the voice matcher picks an ElevenLabs voice for its voice_spec → ONE voice-over rendered (selected script only) → (later) the 20 s video uses that script's scenes + voice-over.

**Generation** (`backend/scripts_gen.py`, task `video_scripts`, smart tier, ≤4 scripts per call, calls in parallel). Every script is built on a pre-assigned *slot*: creative lens (problem→fix demo, day-in-the-life, engineer-to-engineer honesty, playful metaphor, calm documentary, fast-cut montage, before/after, POV, seasonal moment, expert explainer) × audience segment (the winner's `audience_lens` + `IslandProfile.persona_hints`, cycled) × suggested voice direction (gender/age/delivery/pace/energy, all different) × language (the island's language, e.g. Japan → `ja`; for non-English islands slots 4 and 9 are English variants). The prompt carries the brief (brand rules, banned claims), the winning ad + its approved claim (must be kept), the island profile, the run's lessons for the island and this island's predator kill reasons. Post-processing: scenes normalised to 3–6 contiguous scenes covering exactly 0–20 s; on-screen text ≤ 8 words; sentences with a banned claim or a number-claim (`%`, `x`, `times`, `倍`) whose digits are not in the approved copy are dropped from the voice-over / on-screen text; English voice-over trimmed to ≤ 58 words. Missing slots are filled deterministically (always n scripts). Script ids are deterministic: `scr_` + sha1(run|ad|n|regen#)[:8].

**Scoring** (crowd and Jev in parallel). Crowd (task `script_crowd`, fast tier, ~5 twins per call): the winner island's twins (`run.twins`, else the cached `personas_<island>.json`) each see all scripts (scenes, voice-over, the voice *described in words*, music; NOT the target/rationale) in their own shuffled order, rate each 1–5 on appeal / believability / intent (weights 0.4 / 0.25 / 0.35), pick ONE to stop for + optionally one to share. `crowd = 0.4·rating + 0.6·rank_normalise((stops + 0.5·shares)/twins)` (same blend as §12). Jev (task `script_jev`, judge tier, ONE call for all scripts; sees brief view + approved claim + scripts incl. title/target/concept, never crowd scores): strategy_fit, originality, believability, claim_risk, voice_fit, overall (0–10) + quote; `jev = overall/10`. `fitness = ensemble_fitness(crowd, jev, run.settings.jev_weight)`; Jev unavailable → `jev_ok=false`, `fitness = crowd` + a warn log. Auto-select = max fitness (ties: higher Jev, then lower n). Typical real cost ≈ $0.25–0.45 per pipeline (LLM) + one voice-over.

**Voice** (`backend/voice/`, Agent B): `match_voice(spec, script, llm) -> VoiceChoice`, `render_voiceover(script, choice, out_path) -> Asset(kind="audio")`. Imported lazily; missing or raising → `VoiceChoice(provider="none", why="voice adapter unavailable" | "voice adapter failed: …")` is still emitted as `voice_matched` and the voice-over is skipped (warn log). A script that already has a voice-over with the same voice_id is never rendered twice.

### Pydantic models (backend/models.py; mirrored in frontend/src/types.ts)
- VoiceSpec: gender ("female"|"male"|"neutral"), age ("young"|"middle_aged"|"old"), accent (free text, e.g. "british RP", "american", "japanese", "australian"), language (ISO code, e.g. "en", "ja"), delivery ("posh"|"energetic"|"happy"|"warm"|"calm"|"narrator"|"conversational"|"authoritative"|"playful"), pace ("slow"|"medium"|"fast"), energy (1-5), notes (str)
- Scene: idx, start_s, end_s, shot (what we see), camera (move/framing), on_screen_text (≤ 8 words, may be ""), visual_prompt (text-free image prompt), motion_prompt
- VideoScript: id ("scr_xxxxxxxx"), ad_id, run_id, n (1-10), title, concept (1 line), target (audience segment / lens), duration_s=20, scenes [3-6, covering 0..20 s, no gaps], voiceover {text (≈40-55 words for 20 s; island language), language}, voice_spec VoiceSpec, music_mood, rationale, created_by (LLM model label, or "mock LLM (offline)")
- ScriptScore: script_id, island, crowd, jev, fitness (0..1), stops, likes (= shares) counts, top_quotes [≤3 str: "Name: why" from twins that stopped, then "Jev: …"], judge (SOURCE_LABELS joined " + "); additive: rating, attention, n_twins, jev_ok, jev_metrics {strategy_fit, originality, believability, claim_risk, voice_fit} (0-10), jev_quote, judges [SOURCE_LABELS], simulated=true
- VoiceChoice: script_id, provider ("elevenlabs"|"fal-elevenlabs"|"none"), voice_id, name, gender, age, accent, language, descriptive, use_case, preview_url, match_score (0..1), why, candidates [{voice_id,name,match_score,labels}] (≤5)
- AdScripts (run.scripts[ad_id]): scripts [VideoScript], scores {script_id: ScriptScore}, selected (script_id|null), selected_by ("crowd+jev"|"human"|null), selected_reason, voice {script_id: VoiceChoice}, voiceovers {script_id: Asset}
- Asset.kind gains "audio". Run gains `scripts: {ad_id: AdScripts}`.

### Events (append-only, both reducers)
| event | data | reducer |
|---|---|---|
| `scripts_generated` | {ad_id, scripts: [VideoScript]} | run.scripts[ad_id] = fresh AdScripts(scripts) (a regeneration replaces the entry) |
| `script_scored` | {ad_id, score: ScriptScore} (one per script) | entry.scores[score.script_id] = score |
| `script_selected` | {ad_id, script_id, by: "crowd+jev"\|"human", reason} | entry.selected/selected_by/selected_reason |
| `voice_matched` | {ad_id, script_id, choice: VoiceChoice} | entry.voice[script_id] = choice |
| `voiceover_rendered` | {ad_id, script_id, asset: Asset(kind="audio", url=/runs/<run>/assets/<script_id>_vo.mp3, model="elevenlabs:<model_id>", cost_usd)} | entry.voiceovers[script_id] = asset (ad.assets untouched) |

Progress: `log` events (message starts with "Scripts") with `data.scripts = {step: writing|scoring|voice|done|failed, done, total, ad_id, detail?}` (e.g. scoring 4 of 10 → `{step: "scoring", done: 4, total: 10}`; detail ∈ jev_unavailable|voice_skipped|voiceover_failed); a final `{step: "done"}` on success, `{step: "failed"}` on error; spend: `cost_update` (category "llm" for the script/scoring calls, "render" for the voice-over). The LLM context carries the run id as `rid` so the evolution cost hook never double-counts.

### HTTP
- POST /api/runs/{id}/winner/scripts `{ad_id?: str, n?: 10, force?: bool}` → starts generation + scoring + selection + voice in the background, returns `{ok, ad_id, cached}`. Default ad_id = the winner (`run_finished.winner_id`), else the finals leader, else the best alive ad. If the ad already has scripts and not force → `{ok, ad_id, cached: true, selected}` (no spend). 409 `{running: true}` while a scripts job of the run is running. No winner → 409.
- POST /api/runs/{id}/winner/scripts/select `{ad_id, script_id, reason}` → human override (background): `script_selected` by "human" → re-match the voice + render that script's voice-over. Unknown ad/script → 404.
- POST /api/voice/preview — optional (Agent B).

### Module ownership
- backend/scripts_gen.py (Agent A): generate + score + select + orchestration, endpoints, models, events, reducers (state.py), this section.
- backend/voice/ (Agent B): elevenlabs.py adapter + match.py voice matcher (public API above).
- Frontend Scripts UI (Agent C): src/screens/ScriptsScreen.tsx, route `/run/:id/scripts`, nav tab "Scripts", reducer cases, types.
- The 20 s video pipeline (backend/render/video_ad.py, WinnerScreen video player) belongs to another agent.

### The 20 s video from the selected script (v7.1)
`POST /api/runs/{id}/winner/video {ad_id?, force?, confirm_over_budget?, use_script?: true}` builds the video FROM the ad's selected script when there is one (`use_script: false` = the old storyboard path; GET accepts `?use_script=`; both return `script_id`, and GET also `script_title`, `voice_name`). `backend/render/script_ad.py`: one shot per scene at the script's timings (scene 1 Gemini image, later scenes Gemini /edit with scene 1 as reference, each animated with the current i2v model and trimmed to the scene; longer scenes slowed ≤1.25× then held), each scene's on_screen_text burned in (CJK → Noto CJK JP; no CJK font → the line is skipped with a warn), the script's rendered ElevenLabs voice-over (else `render_voiceover` with the VoiceChoice, else the fal TTS voice) fitted to 20 s (pauses shortened, atempo ≤ 1.15), Stable Audio from music_mood ducked under it, end card (headline + CTA + product; a CJK script adds its title) on the last 2.5 s (or after the last scene if the script ends early). Output `assets/<ad>_<script_id>_ad20.mp4` + `.jpg`; cache `video_ad/<ad>/script_<script_id>_<voice_id>/result.json` (another script or voice → new render). `asset_rendered` gains `script_id`; the asset's model string names the script and the voice.
