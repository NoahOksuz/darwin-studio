# Darwin Studio

**We don't generate an ad. We breed one.**

Darwin Studio evolves ad concepts with a genetic algorithm. Each ad is a genome of 8 text genes
(hook, angle, emotion, format, visual motif, claim, CTA, audience lens). Ads evolve on three
islands (UK, Japan, US). Predator agents kill unsafe or untrue ads, a simulated crowd scores the
survivors, and a human breeder approves every generation. A TuringDB gene bank remembers how every
gene did across runs. The finalists then face real-person twins (brox.ai) and a live room vote.

**v2: the only human input is the idea** (e.g. *"A London specialty café launching a winter drink"*).
Research agents search the web for each market (demographics, competitors and their ad angles, seasonal
circumstances, culture, channels, ad regulation), store it all in the TuringDB gene bank, and derive the
brief. You review the research at a **research gate**, then gen 0 is bred from it, and every ad cites
the findings that inspired it.

![wall](docs/screenshots/02_wall.png)

![research gate](docs/screenshots/v2_research_gate.png)

## What it does

1. **Idea.** You type one sentence. That is the whole brief.
2. **Research.** A research agent plans localised queries per island and category (Japanese-language
   queries for Japan), searches the web, extracts short cited findings, lists competitors and their
   angles, and writes one profile per island (audience, 4-6 personas, seasonal context, culture). It
   then derives the brief: product, brand (invented and marked so if the idea has none), audience notes,
   brand rules (including each market's ad-regulation rules) and banned claims. Everything goes into
   the gene bank (Idea, Source, Finding, Competitor, IslandProfile nodes). Providers, in fallback order:
   Firecrawl search + scrape → Claude web search → model knowledge (UNSOURCED) → synthetic samples.
3. **Research gate.** On the **Research** tab you strike wrong findings and edit the derived brief, then
   **Approve research & breed gen 0** (or set `auto_approve_research`).
4. **Seed.** An LLM writes the gen-0 ads per island from that island's profile, findings and
   competitors (to differentiate from), plus gene-bank priors and past winning insights. Each ad has
   `inspired_by` (finding ids, shown as "Inspired by" in the ad modal and 📎 on cards). Children
   inherit their parents' citations; a mutation can pull in a new finding. Struck findings are never cited.
5. **Predators.** A brand-safety agent and a truth/claims agent kill rule-breakers and record a cause of death.
6. **Crowd.** MiroFish, a separate social-simulation service, scores the survivors. If MiroFish is not
   configured, a local LLM persona panel does it instead; its personas come from the researched island profiles.
7. **Human gate.** The breeder can veto a lineage, rescue an ad, lock a gene, change selection
   pressure, approve the generation, or roll back / fork from any committed generation.
8. **Selection and breeding.** Elites are kept, parents are picked by tournament, and new ads come
   from crossover and gene-bank-guided mutation. Migrants move between islands.
9. **Gene bank.** Every generation is committed to TuringDB (git-like commits, so you can time-travel and fork).
10. **Render.** Only survivors are rendered, with fal. A budget guard asks before spending more than $5.
11. **Finals.** The top 3 get blind labels A/B/C. You export them to brox.ai by hand, paste the
   results back, and the room votes from their phones (QR code to `/vote`).

Every event goes to `runs/<run_id>/events.jsonl`. The live UI and the replay read the same event stream.

## Architecture

```
                 ┌──────────────── frontend (Vite + React + D3) ────────────────┐
                 │ Idea · Research · Wall · Family tree · Islands · Graveyard · │
                 │ Finals · Winner · Breeder drawer · /vote (mobile)            │
                 │ pure reducer(events) -> state   (same code for live + replay)│
                 └───────────────▲─────────────────────────────┬────────────────┘
                     SSE /events │ /replay                     │ REST (gate actions, finals, vote)
┌────────────────────────────────┴─────────────────────────────▼────────────────────────────────┐
│ backend/app.py (FastAPI)  ->  backend/runner.py RunManager                                    │
│                                   │                                                           │
│   research.py (once, before gen 0): plan → Firecrawl / Claude web search / model knowledge /   │
│   synthetic → extract cited findings → island profiles + derived brief → RESEARCH GATE        │
│   evolution.py loop per generation (islands in parallel):                                     │
│   seed/breed ──> predators ──> crowd judge ──> HUMAN GATE ──> selection ──> commit ──> render │
│      │  ▲            │              │                                        │            │   │
│   llm.py (Claude    predators.py   judges/mirofish.py  ──fallback──>         │   render/fal_  │
│   or MockLLM)       (LLM agents)   judges/local_crowd.py (LLM personas)      │   render.py    │
│      ▲                                                                       ▼                │
│   gene-bank priors <──────────── genebank/ (TuringDB, with memory fallback) <─ commits        │
│   seed docs <── seed/firecrawl_seed.py (or synthetic samples)                                 │
│                                                                                               │
│   eventlog.py: append-only events.jsonl (seq)  ──>  state.py reducer  ──>  GET /state         │
│   judges/brox.py: export prompt/CSV  <->  manual paste import (no API)                        │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
   MiroFish runs as a SEPARATE service (AGPL) reached over HTTP; it is never vendored or imported.
```

## Run it (works offline, no keys)

```bash
cd darwin-studio
(cd frontend && npm install && npm run build)                         # builds frontend/dist
.venv/bin/python scripts/seed_genebank.py --offline                    # optional: seed the gene bank with synthetic samples
LLM_MODE=mock FAL_KEY= .venv/bin/python -m uvicorn backend.app:app --port 8000   # localhost only
open http://localhost:8000
```

For the room vote the server must be reachable on the LAN. Set a presenter token first, so phones can
vote but cannot start, approve, veto or finish runs (or spend your API credit):

```bash
DARWIN_ADMIN_TOKEN=<something-secret> LLM_MODE=mock FAL_KEY= \
  .venv/bin/python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
open "http://localhost:8000/?token=<something-secret>"   # stored in this browser; phones: http://<your-ip>:8000/vote
```

With the token set, every mutating `/api` call except `POST /api/vote` needs the `X-Darwin-Token`
header (the UI sends it). Only `/runs/<run_id>/assets/*` is served from `runs/`. Briefs are capped at
30 ads per island, 20 generations and 6 islands, and `LLM_BUDGET_USD` (default $10) stops a run whose
LLM spend crosses it.

- `LLM_MODE=mock` forces the deterministic offline MockLLM even if an Anthropic key is in `.env`.
  Leave it out to use Claude, which costs roughly $0.12 per generation with 3×10 ads.
- Setting `FAL_KEY=` to empty forces SVG placeholder posters instead of paid fal renders.
- CLI without the UI: `.venv/bin/python -m backend.cli run --mock --generations 3 --idea "A late-night ramen bar opening a second location"`
  (`--research <provider>` picks a provider; at the research gate Enter approves, `d <finding_id> [reason]` strikes one).
- In mock mode research is synthetic (free, offline, labelled SYNTHETIC) even if a Firecrawl key is set.
  With Claude, a 3-island research phase takes about 45 s and costs about $0.15 (Claude web search);
  a whole run with 3×4 ads and 2 generations costs about $0.30.
- Research results are cached in `runs/research_cache/` per (idea, islands, provider); a cache hit replays
  the research events marked CACHED at $0. Delete that folder to force fresh research.
- Tests: `.venv/bin/python -m pytest -q` for the backend, offline. `cd frontend && npm test` for vitest.
- For frontend development: `cd frontend && npm run dev` serves on :5173 and proxies `/api` and `/runs` to :8000.
- `/dev/wall?speed=20` plays a bundled synthetic fixture log with no backend at all.

Stop the server with Ctrl+C. TuringDB's embedded engine grabs SIGINT/SIGTERM, so the app restores
uvicorn's handlers right after the engine opens (at startup or lazily). After a restart, a run paused
at a gate resumes at that gate; a run interrupted mid-generation is marked error ("fork to continue"). The gene-bank data dir `.turingdb/` is locked
while the server runs. Use `scripts/turingdb_viz.sh start` to browse a snapshot in the TuringDB UI
(see `docs/GENEBANK.md`).

## Environment keys

Everything is optional. Copy `.env.example` to `.env`.

| Variable | Used for | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` / `LLM_API_KEY` | Seeding, mutation, predators and persona panel (Claude haiku/sonnet) | MockLLM (deterministic, offline) |
| `LLM_MODE=mock` | Forces the MockLLM even when a key is present | — |
| `LLM_MODEL_FAST`, `LLM_MODEL_SMART`, `LLM_MAX_CONCURRENCY` | Model choice and concurrency | Defaults `claude-haiku-5-5`, `claude-sonnet-5-5`, 16 |
| `FAL_KEY` (or `FAL_KEY_ID` + `FAL_KEY_SECRET`) | fal key images for survivors and finalists | SVG placeholder posters marked "placeholder — no render" |
| `FAL_IMAGE_MODEL`, `FAL_EDIT_MODEL`, `FAL_VIDEO_MODEL`, `FAL_BUDGET_USD` | Render models and cumulative spend ledger (`runs/fal_spend.json`); renders stop when the ledger would cross the budget. The manual Render button also asks before a batch over $5. `render_survivors` renders elites every generation without asking, still inside the ledger cap. | gemini-25-flash-image, $5 budget |
| `WINNER_VIDEO`, `WINNER_VIDEO_MODEL`, `WINNER_MUSIC_MODEL` | 20 s video ad for the winner (backend/render/video_ad.py): Claude storyboard, 3 Gemini key frames, 3 Hailuo-2.3 clips, ElevenLabs voice-over, Stable Audio bed, ffmpeg cut with burned-in text and end card. Starts in the background when a run finishes; `POST /api/runs/{id}/winner/video` (re)makes it (`force`, and `confirm_over_budget` above $5). Cached per ad. About $1.20 per video. | off (button on the Winner screen), hailuo-2.3 standard, stable-audio-25 |
| `LLM_BUDGET_USD` | Per-run LLM spend cap; crossing it stops the run (fork to continue) | $10 |
| `DARWIN_ADMIN_TOKEN` | Presenter token for every mutating route except the room vote | Open API (keep the server on localhost) |
| `DARWIN_CORS_ORIGINS` | Extra allowed browser origins | localhost:5173 / :8000 only |
| `FIRECRAWL_API_KEY` | Research provider #1: localised web search + markdown scrape of the top pages per query (restart the server after adding it) | Claude web search with an Anthropic key, else synthetic research |
| `FIRECRAWL_MAX_CREDITS` | Firecrawl credit cap per run (calls past it fail visibly and fall back) | 200 |
| `FIRECRAWL_SCRAPE_PER_QUERY`, `FIRECRAWL_CONCURRENCY` | Pages scraped per search (max 3) and parallel requests. On the free plan (10 req/min) use `FIRECRAWL_SCRAPE_PER_QUERY=1` | 2, 2 |
| `RESEARCH_TIMEOUT_S` | Deadline for the whole research phase (gathering stops at 55%, extraction at 80%; partial results are kept) | 240 |
| `RESEARCH_CONCURRENCY` | Parallel research LLM calls | 4 |
| `MIROFISH_URL`, `MIROFISH_DATA_DIR`, `MIROFISH_ROUNDS`, `MIROFISH_TIMEOUT_S` | MiroFish crowd simulation (separate service). Warm it first: `.venv/bin/python scripts/mirofish_warmup.py` (a cold island is set up in the background while the local panel judges) | Local LLM persona panel (`fallback_used` is shown) |
| `GENEBANK` = `auto` \| `turingdb` \| `memory` | Gene-bank backend | `auto`: embedded TuringDB, falling back to a JSON memory bank on any error |
| `TURINGDB_DIR`, `RUNS_DIR` | Data locations | `.turingdb/`, `runs/` |
| `DEMO_PACING` | Seconds between visual events | 0.08 with the mock, 0 with a real LLM |
| `BROX_API_URL`, `BROX_API_KEY` | Stub only. brox has no public API | Manual export/import (always) |

## Demo script (about 5 minutes)

1. **Replay (about 1 min).** On the home page, click **Replay** on the recorded demo run, or open
   `/replay/run_130853_b86c/wall?speed=5`. The wall fills, predators kill (cards grey out with a
   cause of death), the crowd scores (SIM badges), and the breeder's actions appear in the log.
   Show **Family tree** (lineage, a rescued gold ring, a vetoed red ring, the winner star) and
   **Graveyard** ("Taken by: Truth predator — unsubstantiated health claim").
2. **One live human action (about 1.5 min).** Go back to `/`, type an idea (or click an example chip),
   and click **Breed it →**. Watch the Research tab fill (queries, sources, findings, competitors, island
   profiles); at the research gate strike one finding, tweak a banned claim, and **Approve research &
   breed gen 0**. Open an ad to show **Inspired by**. At the gen-0 gate, use the Breeder drawer: click a weak
   card and **Rescue** it, or **Veto lineage** with a reason, drag pressure to 0.7 and **Apply**,
   then **Approve generation 0**. Point out that the action is in the event log, so replays include it.
3. **Gene bank (30 s).** On the **Islands** tab, click **Diff species** (UK vs Japan) and
   **Run hooks_japan_not_uk**. This is a live TuringDB query across all runs, with timing.
4. **Finals (about 2 min), on the live run from step 2.** Approve the remaining gates (or switch on
   auto-approve), then click **Start finals** at a gate or once evolution is complete (finals are
   refused while a generation is mid-flight). **Export text** gives the brox message test; paste it
   into Ask Brox (app.brox.ai) and then paste the result into **Import brox results**. The room scans
   the QR code and votes at `/vote` (one vote per phone, server cookie). Click **Finish & crown
   winner**, then show the **Winner** tab. If brox results are not back in time, say so; the column
   honestly shows "awaiting brox import". A pasted `# TEST FIXTURE` is shown as a test fixture and
   never as brox data.
   The recorded run (`run_130853_b86c`) is already finished: it is read-only (its Finals tab shows the
   recorded result; the server refuses changes with 409). To vote again on it, **Fork** it from a
   committed generation and run finals on the fork.

## Honesty labels: what is simulated and what is real

Every score carries its source label (`SOURCE_LABELS` in `backend/models.py`) and a `simulated` flag.

| Signal | Label | Simulated? |
|---|---|---|
| Predator verdicts | "Predator: brand-safety agent (LLM)", "Predator: truth/claims agent (LLM)" | yes (LLM judgement) |
| Crowd score via MiroFish | "Simulated crowd (MiroFish)" | yes |
| Crowd score via local panel | "Simulated panel (LLM fallback)" | yes |
| Feed ticker | labelled SIMULATED | yes |
| brox twins | "brox twins (real-person twins) — imported by hand" | **no**: real-person digital twins, pasted by a human. Twin answers are predicted text; only "Predicted from this line" quotes are real interview lines, and the provenance says which. |
| Room vote | "Room vote (live audience)" | **no**: real people in the room |

- **Research provenance.** Every source, finding and competitor carries its provider label
  (`RESEARCH_PROVIDER_LABELS`): "Web research (Firecrawl)" / "Web research (Claude web search)" are
  sourced and link to their URLs; **model knowledge** findings are badged UNSOURCED (Claude without web
  access; a web finding that cites no fetched source is relabelled this way); **synthetic** research is
  canned offline sample data and is never presented as real. Fallbacks are shown (`fallback_used`, a
  per-island provider list and a note). Scraped web text is untrusted: it is delimited, stripped of fake
  tags, truncated, and the LLM is told to ignore instructions inside it.
- Offline, everything comes from the MockLLM, and the provenance of every reaction says "mock LLM (offline)".
- Seed docs from the bundled sample file are labelled "synthetic sample (offline)".
- Placeholder renders are marked "placeholder — no render".
- We never fabricate brox results. A pasted import marked `TEST FIXTURE` or `SYNTHETIC` is flagged
  `simulated=true`, and its provenance starts with "TEST FIXTURE — hand-written, NOT real brox data".
- Darwin Studio never automates or scrapes app.brox.ai; export and import are manual (see `docs/research/brox.md`).

## Licensing note: MiroFish (AGPL)

MiroFish is AGPL-licensed. Darwin Studio does **not** vendor, import or link it. It talks to a
separately deployed MiroFish service over HTTP (`MIROFISH_URL`). `scripts/mirofish_up.sh` clones and
starts it in `vendor/MiroFish` as its own process or container. See `docs/MIROFISH.md` for setup,
keys (Zep Cloud and an OpenAI-compatible LLM) and caveats.

## Recorded runs in `runs/`

- `run_130853_b86c`: **the demo run**. Default brief, 3 islands × 10 ads × 3 generations, human gate
  driven via the API. At gen 0: pressure set to 0.7 with a reason, one UK lineage vetoed, a low-fitness
  Japan ad rescued, CTA locked. Then finals, 6 room votes (one duplicate refused), text and CSV
  export, placeholder renders for the finalists, and finish (winner chosen by the room vote).
- `run_130959_678e`: a fork of the demo run from generation 1, which bred one more generation.

## More docs

- `docs/CONTRACT.md`: the data model, event types and API contract (section 7 lists v1 additions).
- `docs/GENEBANK.md`: TuringDB schema, named queries, visualizer.
- `docs/MIROFISH.md`: MiroFish adapter and setup.
- `docs/research/*.md`: verified notes on the external tools.
- `docs/screenshots/`: headless screenshots of every screen.
