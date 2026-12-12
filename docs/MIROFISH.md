# MiroFish judge (optional, simulated crowd)

`backend/judges/mirofish.py` → `MiroFishJudge` (kind `mirofish`, label **"Simulated crowd (MiroFish)"**).
It is optional. With no `MIROFISH_URL`, or on any error or timeout, it raises `MiroFishUnavailable`. The engine then falls back to LocalCrowd and labels the generation that way (`fallback_used=true`).

The API details come from `docs/research/mirofish.md`, which was checked against the MiroFish source but **never run**. All timings below are estimates.

## Licence boundary
MiroFish (https://github.com/666ghj/MiroFish) is **AGPL-3.0**:
- We run it as a separate, unmodified service, cloned into `vendor/MiroFish`. `vendor/` is gitignored.
- We talk to it only over HTTP.
- We edit one of its *data* files, `simulation_config.json`, on the shared uploads volume.
- None of its code is copied into this repo.

## What you need (the user must get these; we can't)
1. **A Zep Cloud account and API key** (https://www.getzep.com). MiroFish won't boot without `ZEP_API_KEY`, and self-hosted Zep is rejected. The free tier is 10k credits/month, which should cover a small seed document (credits per chunk are unverified).
2. **An OpenAI-compatible LLM key whose model supports OpenAI-style tool calling.** OASIS agents act through tool calls. `gpt-4o-mini` on `https://api.openai.com/v1` is the safe choice. Claude behind an OpenAI-compatible URL is **unverified**.
3. Docker with `docker compose`. Or run from source with `uv` and Python 3.11/3.12.

## Setup
```bash
export MIROFISH_LLM_API_KEY=...         # not echoed, written to vendor/MiroFish/.env (mode 600)
export ZEP_API_KEY=...
export MIROFISH_LLM_BASE_URL=https://api.openai.com/v1   # optional
export MIROFISH_LLM_MODEL=gpt-4o-mini                    # optional
scripts/mirofish_up.sh                  # clone, write .env, docker compose up -d, wait for /health
# then export what it prints:
export MIROFISH_URL=http://localhost:5001
export MIROFISH_DATA_DIR=$PWD/vendor/MiroFish/backend/uploads
```
Optional tuning:

| Variable | Default | Meaning |
|---|---|---|
| `MIROFISH_ROUNDS` | 6 | Rounds per evaluation |
| `MIROFISH_TIMEOUT_S` | 300 | Limit for one evaluation run |
| `MIROFISH_SETUP_TIMEOUT_S` | 900 | Limit for the one-time setup per island |
| `MIROFISH_PLATFORM` | `twitter` | Use `reddit` to also get comments |

`MIROFISH_DATA_DIR` must be our filesystem path to MiroFish's `backend/uploads` (the docker bind mount). Pointing it at `.../uploads/simulations` also works. If Docker created the folder as root, `chown` it so we can write the config.

## What happens
**Once per island**, cached in `runs/mirofish_cache.json` and keyed by URL + island + brief:
1. `POST /api/graph/ontology/generate` (multipart). The seed `.md` contains:
   - the brief
   - audience notes for the island
   - brand rules
   - `genebank.export_seed_material(brief, island)`, if a gene bank is available
2. `POST /api/graph/build` → poll `GET /api/graph/task/<id>` until it completes → `graph_id`.
3. `POST /api/simulation/create` (twitter + reddit enabled) → `simulation_id`.
4. `POST /api/simulation/prepare` → poll `POST /api/simulation/prepare/status` until `ready`.

**Each `evaluate(ads, island)`:**
1. Patch `uploads/simulations/<sim_id>/simulation_config.json`:
   - `event_config.initial_posts` gets one post per ad. Content is `headline + script + [ad:<id>]`. Each ad gets a **distinct** `poster_agent_id`, and posters are chosen with similar influence.
   - Every agent gets `active_hours` = 0..23 and `activity_level` ≥ 0.8.
   - `off_peak_hours = []` and `agents_per_hour` = 10..20.
   - Without this patch, a short run starts at simulated midnight and nobody reacts.
2. `POST /api/simulation/start {platform, max_rounds, force: true, enable_graph_memory_update: false}`. `force` re-uses the prepared personas and config.
3. Poll `GET /run-status` until `<platform>_completed` (or `runner_status` is completed or stopped). Past `MIROFISH_TIMEOUT_S` it raises `MiroFishUnavailable`.
4. Page through `GET /posts` and `GET /actions` (and `/comments` on Reddit), then `POST /close-env`. `close-env` also runs on failure or timeout.
5. Match posts to ads by the `[ad:<id>]` tag, falling back to exact content. Count reposts and quotes (child posts with `original_post_id`), likes and dislikes (columns on the post row), and comments.
6. Stream notable actions to `on_feed`: reposts, quotes/comments with their text, and likes. There is a cap of 40 per evaluation.

Each stage's real wall-clock time is logged (`darwin.mirofish` logger) and kept in `judge.last_timings`.

## How fitness is computed
- `raw = reposts*3 + quotes*3 + comments*2 + likes`
- `spread = log1p(raw) / log1p(max(batch_max_raw, 10))`. This is relative to the best ad in the batch, with a floor of 10 so a dead batch doesn't award 1.0. The result is in 0..1.
- `sentiment` is a simple word-list score over quote and comment texts, in -1..1. It is 0 when there are no texts.
- `score = 0.75*spread + 0.25*(sentiment+1)/2 − min(0.15, 0.03*dislikes)`, clipped to 0..1.
- Metrics stored on the Reaction: `spread, likes, reposts, quotes, comments, sentiment, dislikes, raw_spread`.
- Provenance is `"MiroFish sim <id>, <n> rounds"`. `simulated=True`, always.

## Expected timings (estimates, unverified)

| Stage | Estimate |
|---|---|
| Ontology generation | 10–40 s |
| Zep graph build | 1–5 min |
| Prepare (20–30 agents) | 1–4 min |
| **One-time setup per island** | **≈5–10 min**. Do it before the demo, then the cache is used. |
| Each evaluation (6–10 rounds, twitter, gpt-4o-mini) | ≈1–3 min + process start |
| Three islands | Run in parallel, one simulation each |

For a live demo, warm the cache first: `.venv/bin/python scripts/mirofish_warmup.py` (one-time setup per island, bounded by `MIROFISH_SETUP_TIMEOUT_S`; during a run a cold island is set up in the background while the local panel judges). Use the default `judge=auto` so any hiccup falls back to LocalCrowd.

## Honest caveats
- It is a **simulation**: LLM agents, not people. Every MiroFish score is labelled "Simulated crowd (MiroFish)" with `simulated=True`.
- It is stochastic: OASIS `random` is unseeded. With 6 rounds and about 10–20 agents the counts are small and noisy.
- Spread is normalised **within a batch**, so scores from different generations are not strictly comparable.
- The ads are seeded artificially at round 0 by poster agents. Post order and poster influence can bias reach, which we reduce by picking posters with similar influence.
- On Twitter (the default) there are no comments. Replies show up as quotes.
- The sentiment lexicon is crude, which is why it carries only 25% of the weight.
- The persona language follows `Accept-Language: en`, which we send on every call. Seed docs are English.
- Unverified: whether agent_id equals OASIS user_id (we match by content tag, so it doesn't matter), real timings and costs, and Zep credit use.
- If more ads arrive than (agents − 1), the judge refuses with `MiroFishUnavailable` and does not post a partial set.
