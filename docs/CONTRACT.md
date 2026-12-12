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

Selection pressure p∈[0,1]: tournament size k = 2 + round(4p); number of survivors kept as parents = round(parents_count * (1.25 - 0.75p)) clipped; everything not elite/parent/rescued is culled with cause "outcompeted (fitness 0.41 < cutoff 0.55)".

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
