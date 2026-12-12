# MiroFish — research note (adapter target for `evaluate(ads, island) -> reactions`)

Status: source-verified on 2026-12-12 from a shallow clone. Nothing was run.

## Sources read
- Repo: https://github.com/666ghj/MiroFish (verified through the GitHub API: `666ghj/MiroFish`, about 88k stars, license `AGPL-3.0`, last push 2026-10-16).
  The clone was at commit `7657031ac01184afe2cb220f5ee3545573b5e843` (2026-10-02) in `/tmp/claude-1000/s/100571603512/scratchpad/research/mirofish`.
- Files read: `README.md` (English), `.env.example`, `docker-compose.yml`, `Dockerfile`, `package.json`, `backend/pyproject.toml`, `backend/requirements.txt`, `backend/run.py`, `backend/app/__init__.py`, `backend/app/config.py`, `backend/app/api/graph.py`, `backend/app/api/simulation.py`, `backend/app/models/{task,project}.py`, `backend/app/services/{simulation_runner,simulation_manager,simulation_config_generator,graph_builder}.py`, `backend/app/utils/{locale,ontology,openai_chat_compat}.py`, `backend/scripts/run_parallel_simulation.py`, `locales/languages.json`.
- OASIS SQLite schema (main branch, **not** pinned to the 0.2.5 tag): https://raw.githubusercontent.com/camel-ai/oasis/main/oasis/social_platform/schema/{post,comment,trace,like}.sql
- Zep pricing: https://www.getzep.com/pricing

## Licensing
The project is AGPL-3.0. Run it as a separate, unmodified service (Docker container) and talk to it only over HTTP and through its data files. Do not copy or vendor any of its code into Darwin Studio. Our adapter must be written from scratch against the HTTP contract below.

## What it is
- Backend: **Flask** (not FastAPI), Python `>=3.11,<3.13`, managed with `uv`. Frontend: Vue/Vite (we don't need it).
- Simulation engine: **OASIS** (`camel-oasis==0.2.5`, `camel-ai==0.2.78`). It runs in a **subprocess** per simulation and writes a SQLite DB per platform.
- Memory/knowledge graph: **Zep Cloud** (`zep-cloud==3.25.0`). **Hard requirement**: `Config.validate()` exits at startup if `ZEP_API_KEY` is missing. It also rejects `ZEP_API_URL` ("MiroFish 仅连接 Zep Cloud"), so self-hosted Zep is **not** supported.
- LLM: any OpenAI-SDK-compatible endpoint (`openai>=1.0.0`; OASIS uses camel `ModelFactory.create(model_platform=ModelPlatformType.OPENAI, model_type=LLM_MODEL_NAME)`).

## Env vars (`.env` at the repo root, or the container env)
| var | required | default / notes |
|---|---|---|
| `LLM_API_KEY` | yes | copied into `OPENAI_API_KEY` for camel/OASIS |
| `LLM_BASE_URL` | no | code default `https://api.openai.com/v1`; `.env.example` uses `https://dashscope.aliyuncs.com/compatible-mode/v1` (Alibaba Qwen) |
| `LLM_MODEL_NAME` | no | code default `gpt-4o-mini`; `.env.example` uses `qwen-plus` |
| `ZEP_API_KEY` | **yes** | Zep Cloud key |
| `LLM_BOOST_API_KEY`, `LLM_BOOST_BASE_URL`, `LLM_BOOST_MODEL_NAME` | no | second LLM for parallel mode. The `.env.example` comment says to **omit these keys entirely** if unused. |
| `FLASK_HOST` / `FLASK_PORT` | no | `0.0.0.0` / `5001` |
| `FLASK_DEBUG` | no | `False` |
| `OASIS_DEFAULT_MAX_ROUNDS` | no | `10` |
| `SECRET_KEY` | no | |
| `REPORT_AGENT_MAX_TOOL_CALLS`, `REPORT_AGENT_MAX_REFLECTION_ROUNDS`, `REPORT_AGENT_TEMPERATURE` | no | used only by the report agent |

Uploads allowed: `pdf, md, txt, markdown`, up to 50 MB in total.

## Install / start
```bash
# Docker (image runs `npm run dev`, i.e. frontend + backend in dev mode)
cp .env.example .env   # fill LLM_API_KEY, ZEP_API_KEY (and LLM_BASE_URL/LLM_MODEL_NAME)
docker compose up -d   # image ghcr.io/666ghj/mirofish:latest, ports 3000 (UI) and 5001 (API)
                       # volume ./backend/uploads:/app/backend/uploads   <-- we rely on this
# From source
npm run setup:all && npm run backend      # backend only: cd backend && uv run python run.py
```
Health check: `GET http://localhost:5001/health` returns `{"status":"ok","service":"MiroFish Backend"}`.

## HTTP API (from the route source; base `http://localhost:5001`)
Every response is wrapped as `{"success": bool, "data": {...}}`, or `{"success": false, "error": "..."}` on failure (500s also include `traceback`). CORS is `*` on `/api/*`.

**Locale:** send the header `Accept-Language: en`. It must be the exact string `en`; anything else, including `en-US,...`, falls back to `zh`. The value controls the language of messages **and** of the LLM-generated ontology, personas and seeded posts (`get_language_instruction()`). The locale is passed into background threads.

### 1. Create project + upload seeds + ontology (synchronous LLM call)
`POST /api/graph/ontology/generate`, `multipart/form-data`
- `files` (one or more, pdf/md/txt), `simulation_requirement` (required, natural-language goal), `project_name` (optional), `additional_context` (optional)
- Returns `data: {project_id:"proj_…", project_name, ontology:{entity_types:[…], edge_types:[…]}, analysis_summary, files:[{filename,size}], total_text_length}`
- The ontology is capped at 10 entity and 10 edge types (`MAX_ONTOLOGY_TYPES = 10`).

### 2. Build the knowledge graph in Zep (async)
`POST /api/graph/build`, JSON `{project_id, graph_name?, chunk_size?=500, chunk_overlap?=50, force?:bool}`
- Returns `data: {project_id, task_id, message}`. If the graph is already built it returns `reused: true` and `graph_id`.
- Poll `GET /api/graph/task/<task_id>`, which returns `data: {task_id, task_type, status: pending|processing|completed|failed, progress 0-100, message, progress_detail, result, error, metadata}`.
  On completion, `result = {project_id, graph_id, node_count, edge_count, chunk_count, zep_batch_id}`.
- Alternative: `GET /api/graph/project/<project_id>` returns `data.status ∈ created|ontology_generated|graph_building|graph_completed|failed` and `data.graph_id`.
- Tasks live **in memory** (`TaskManager` singleton). A backend restart loses task IDs; projects persist on disk.

### 3. Create a simulation
`POST /api/simulation/create` with `{project_id, graph_id?, enable_twitter?=true, enable_reddit?=true}`
- Returns `data: {simulation_id:"sim_…", project_id, graph_id, enable_twitter, enable_reddit, status:"created", entities_count, profiles_count, entity_types, profiles_generated, config_generated, config_reasoning, current_round, twitter_status, reddit_status, created_at, updated_at, error}`

### 4. Prepare: personas + LLM-generated simulation config (async)
`POST /api/simulation/prepare` with `{simulation_id, entity_types?:[...], use_llm_for_profiles?=true, parallel_profile_count?=5, force_regenerate?=false}`
- Returns `data: {simulation_id, task_id, status:"preparing", ...}`, or `already_prepared:true, prepare_info{...}` if it was already done.
- Poll `POST /api/simulation/prepare/status` with `{task_id?, simulation_id?}`. Ready when `data.status == "ready"` / `already_prepared == true` (or the task `status == "completed"`, `progress 100`).
- Stages and weights: reading 0-20 %, generating_profiles 20-70 %, generating_config 70-90 %, copying_scripts 90-100 %.
- Agents come **one per Zep graph entity**. The agent count is not set directly; it follows from the seed docs and the `entity_types` filter.
- Writes `backend/uploads/simulations/<sim_id>/{state.json, simulation_config.json, reddit_profiles.json, twitter_profiles.csv}`.
- Inspect with `GET /api/simulation/<sim_id>/profiles` and `GET /api/simulation/<sim_id>/config`. **There is no HTTP endpoint to modify the config.**

### 5. Run
`POST /api/simulation/start` with `{simulation_id, platform?: "twitter"|"reddit"|"parallel" (default parallel), max_rounds?: int>0, enable_graph_memory_update?: bool=false, force?: bool=false}`
- Returns `data: {simulation_id, runner_status, process_pid, twitter_running, reddit_running, started_at, ..., max_rounds_applied?, graph_memory_update_enabled, force_restarted}`
- `force:true` stops a running sim and deletes `run_state.json, simulation.log, stdout/stderr.log, twitter_simulation.db, reddit_simulation.db, env_status.json, */actions.jsonl`. It **keeps `simulation_config.json` and the profiles**, which lets us re-run the same population cheaply.
- Rounds: `total_rounds = total_simulation_hours*60 / minutes_per_round` (LLM-generated, default 72 h × 60 min = 72 rounds), truncated by `max_rounds`.
- Keep `enable_graph_memory_update=false`, so no Zep writes happen during runs.

### 6. Poll
`GET /api/simulation/<sim_id>/run-status` returns `data: {simulation_id, runner_status: idle|starting|running|paused|stopping|stopped|completed|failed, current_round, total_rounds, simulated_hours, total_simulation_hours, progress_percent, twitter_current_round, reddit_current_round, twitter_running, reddit_running, twitter_completed, reddit_completed, twitter_actions_count, reddit_actions_count, total_actions_count, started_at, updated_at, completed_at, error, process_pid}`

**Gotcha:** the runner script is started **without** `--no-wait`, so after the last round the OASIS process stays alive in "wait for commands" mode (for interviews). `runner_status` only becomes `completed` once the process exits. Treat `twitter_completed` / `reddit_completed == true` as "done", then call `POST /api/simulation/close-env` with `{simulation_id, timeout?:30}` (or `POST /api/simulation/stop` with `{simulation_id}`).

### 7. Results
- `GET /api/simulation/<sim_id>/posts?platform=twitter|reddit&limit=50&offset=0` returns `data:{platform,total,count,posts:[<raw OASIS post row>]}`. This is `SELECT * FROM post ORDER BY created_at DESC`.
  OASIS `post` columns (main-branch schema): `post_id, user_id, original_post_id (NULL unless repost/quote), content, quote_content, created_at, num_likes, num_dislikes, num_shares (= reposts + quotes), num_reports`.
  **UNVERIFIED** whether `num_reports` exists in 0.2.5.
- `GET /api/simulation/<sim_id>/comments?platform=reddit&post_id=<id>&limit&offset` returns `data:{count, comments:[{comment_id, post_id, user_id, content, created_at, num_likes, num_dislikes}]}`. Comments exist **only on Reddit**: the Twitter action set has no `CREATE_COMMENT`.
- `GET /api/simulation/<sim_id>/actions?limit=100&offset=0&platform&agent_id&round_num` returns `data:{count, actions:[{round_num, timestamp, platform, agent_id, agent_name, action_type, action_args, result, success}]}`.
  `action_args` keys can include `content, post_id, comment_id, quoted_id, new_post_id, follow_id, query, like_id, dislike_id`, plus enrichment such as `post_content, post_author_name, original_content, original_author_name`.
- Other read endpoints:
  - `GET /api/simulation/<sim_id>/run-status/detail?platform=` returns all actions.
  - `GET /api/simulation/<sim_id>/timeline?start_round&end_round` gives per-round summaries.
  - `GET /api/simulation/<sim_id>/agent-stats` gives per-agent counts.
- Action types:
  - Twitter: `CREATE_POST, LIKE_POST, REPOST, FOLLOW, DO_NOTHING, QUOTE_POST`
  - Reddit: `LIKE_POST, DISLIKE_POST, CREATE_POST, CREATE_COMMENT, LIKE_COMMENT, DISLIKE_COMMENT, SEARCH_POSTS, SEARCH_USER, TREND, REFRESH, DO_NOTHING, FOLLOW, MUTE`
- Optional extras: interviews (`POST /api/simulation/interview`, `/interview/batch`, `/interview/all`) while the env is alive, and the report agent (`/api/report/*`). We don't need them.

## Can we inject OUR ad posts and measure spread? Yes, but only through the config file, not HTTP
- The run script reads `simulation_config.json` → `event_config.initial_posts: [{content, poster_type, poster_agent_id}]` and publishes them as `ManualAction(CREATE_POST)` in **round 0**. After that, the LLM agents react: like, repost, quote, comment.
- `event_config.scheduled_events` exists in the dataclass but is **not used** by the run script, so we can inject at round 0 only.
- Nothing in the HTTP API writes the config. The only supported path is to edit `uploads/simulations/<sim_id>/simulation_config.json` on disk before `/start`. Docker compose bind-mounts `./backend/uploads`, so our backend can write it. That only edits a data file and changes no MiroFish code, so it stays clean under AGPL.
- Twitter path (`run_twitter_simulation.py`): initial actions are a dict keyed by agent, so **two posts with the same `poster_agent_id` overwrite each other**. Give every ad a distinct poster agent. The parallel script handles lists, but keep posters distinct anyway.
- Measuring spread per ad:
  1. Fetch all posts. Page with `limit`/`offset` until `total` is reached, because order is DESC and the round-0 ads end up at the tail.
  2. Find each ad's `post_id` by exact `content` match.
  3. Read `num_likes`, `num_dislikes`, `num_shares`, the count of posts whose `original_post_id == ad.post_id` (reposts/quotes, with `quote_content` holding the quote text), and on Reddit `/comments?post_id=`.
  4. Alternatively, aggregate `/actions` on `action_args.post_id` / `quoted_id` / `original_content`.
- Agent ID vs OASIS `user_id`: MiroFish treats them as the same ID (`agent_names[user_id]`). Matching ads by content avoids relying on that (**UNVERIFIED** for off-by-one).

## Blockers / gotchas
1. **Zep Cloud account and key are mandatory**, even just to boot. Free tier: "10,000 credits a month, limits apply". Paid plans start at Flex $125/mo (50k credits, 600 req/min).
   Credits per graph episode/chunk are **UNVERIFIED**. A small seed doc of about 20 chunks should fit the free tier. Creating the account is the user's job; we must not do it.
2. **Run timing trap:** round `r` maps to simulated hour `(r*minutes_per_round/60) % 24`, starting at hour 0.
   - Hours 0-5 are off-peak (multiplier 0.05 in the generated default), and agents' `active_hours` default to `8..22`.
   - Result: **a short run (`max_rounds` ≤ 8 at 60 min/round) activates almost no agents**, and the ads get no reactions.
   - Fix: when editing the config, set every `agent_configs[i].active_hours = list(range(24))`, `time_config.off_peak_hours = []`, and `agents_per_hour_min/max` to the size we want (e.g. 10/20).
   - `activity_level` is a per-agent probability per round. Raise it (e.g. 0.8) for denser reactions.
3. Defaults are Chinese: the `.env.example` LLM is Qwen/DashScope, the default locale is `zh`, and time config comments describe Chinese daily routines. Fix with `Accept-Language: en` on **every** call, plus an OpenAI-compatible model of our choice.
4. LLM compatibility:
   - JSON mode (`response_format={"type":"json_object"}`) is used for profiles. There is a fallback if the provider rejects it.
   - OASIS agents act through camel tool and function calling, so the model must support OpenAI-style tool calls.
   - Using Claude through an OpenAI-compatible base URL is **UNVERIFIED**. The safest choice is `gpt-4o-mini` or another OpenAI-native model.
   - `semaphore=30` concurrent LLM calls per platform.
5. Cost: the README warns of "high consumption, try simulations with fewer than 40 rounds first". Per round, about `agents_per_hour` LLM calls per platform. Use `platform:"twitter"` (or `reddit`) alone to halve cost.
6. Prepared-check quirk: `_check_simulation_prepared` requires **both** `reddit_profiles.json` and `twitter_profiles.csv`. Keep both platforms enabled at `/create` and choose the platform at `/start` (**UNVERIFIED** what happens with one platform disabled).
7. Tasks are kept in memory (lost on restart). The backend is a Flask dev server (`threaded=True`), and the Docker image runs `npm run dev`. That is fine for a hackathon, not for production.
8. One simulation at a time per `sim_id`: `/start` while running → error unless `force:true`. For parallel islands, create several simulations from the same project/graph and prepare each one (each prepare costs persona LLM calls), or run islands sequentially on one prepared simulation.
9. Stochastic: `random` is unseeded, so use repeated runs or larger populations to reduce variance.

## Realistic timing (estimated, UNVERIFIED — nothing was run)
| step | rough time |
|---|---|
| ontology/generate (1 LLM call) | 10-40 s |
| graph/build (Zep async ingestion, small doc) | 1-5 min |
| prepare (≈1 LLM call per entity, parallel 5, + config calls); 20-30 agents | 1-4 min |
| one-time setup total | **≈ 5-10 min** |
| per evaluation run: 10 rounds × 10-20 active agents, gpt-4o-mini, twitter only | **≈ 1-3 min** + process startup |

Plan: do the setup once per "island/audience" at app start, then reuse the prepared simulation for each GA generation via `force:true` restarts.

## Proposed adapter call sequence
One-time per island (audience):
1. `POST /api/graph/ontology/generate` (multipart: audience/market brief `.md` as `files`; `simulation_requirement` = "Simulate how <audience> reacts to ads for <product> on social media") → `project_id`
2. `POST /api/graph/build {project_id}` → poll `GET /api/graph/task/<task_id>` until `completed` → `graph_id`
3. `POST /api/simulation/create {project_id, graph_id}` → `simulation_id`
4. `POST /api/simulation/prepare {simulation_id}` → poll `POST /api/simulation/prepare/status {task_id, simulation_id}` until `status=="ready"`
5. `GET /api/simulation/<sim_id>/profiles` → cache agent list, pick poster agents (e.g. low-influence "brand" accounts)

Per `evaluate(ads, island)`:
1. Edit `uploads/simulations/<sim_id>/simulation_config.json` (shared volume):
   - set `event_config.initial_posts = [{"content": ad.text, "poster_type": "...", "poster_agent_id": distinct_id}]`
   - set `active_hours` for all agents to 0-23, `off_peak_hours=[]`
   - optionally set `hot_topics`
2. `POST /api/simulation/start {simulation_id, platform:"twitter", max_rounds:N, force:true}`
3. Poll `GET /api/simulation/<sim_id>/run-status` every 3-5 s until `twitter_completed` (or `runner_status in {completed, failed, stopped}`)
4. `GET /api/simulation/<sim_id>/posts?platform=twitter&limit=500` (page until `total`), plus `/actions?platform=twitter&limit=1000` if needed
5. `POST /api/simulation/close-env {simulation_id}`
6. Compute per-ad `{likes, dislikes, shares, reposts, quotes, comments, reach_proxy}` → fitness

## Minimal Python sketch (our own code, httpx)
```python
import json, time, pathlib, httpx

BASE = "http://localhost:5001"
H = {"Accept-Language": "en"}
UPLOADS = pathlib.Path("./mirofish/backend/uploads/simulations")  # docker bind mount

def _ok(r: httpx.Response) -> dict:
    j = r.json()
    if not j.get("success"):
        raise RuntimeError(j.get("error"))
    return j["data"]

def setup_island(c: httpx.Client, brief_path: str, requirement: str) -> str:
    with open(brief_path, "rb") as f:
        d = _ok(c.post(f"{BASE}/api/graph/ontology/generate", headers=H,
                       data={"simulation_requirement": requirement, "project_name": "darwin"},
                       files={"files": (pathlib.Path(brief_path).name, f, "text/markdown")},
                       timeout=180))
    pid = d["project_id"]
    task = _ok(c.post(f"{BASE}/api/graph/build", headers=H, json={"project_id": pid}))["task_id"]
    while (t := _ok(c.get(f"{BASE}/api/graph/task/{task}", headers=H)))["status"] not in ("completed", "failed"):
        time.sleep(5)
    if t["status"] == "failed":
        raise RuntimeError(t["error"])
    sid = _ok(c.post(f"{BASE}/api/simulation/create", headers=H,
                     json={"project_id": pid, "graph_id": t["result"]["graph_id"]}))["simulation_id"]
    p = _ok(c.post(f"{BASE}/api/simulation/prepare", headers=H, json={"simulation_id": sid}))
    while not p.get("already_prepared") and p.get("status") != "ready":
        if p.get("status") == "failed":
            raise RuntimeError(p.get("error"))
        time.sleep(5)
        p = _ok(c.post(f"{BASE}/api/simulation/prepare/status", headers=H,
                       json={"task_id": p.get("task_id"), "simulation_id": sid}))
    return sid

def evaluate(c: httpx.Client, sid: str, ads: list[dict], rounds: int = 10) -> dict[str, dict]:
    cfg_path = UPLOADS / sid / "simulation_config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    agents = cfg["agent_configs"]
    for a in agents:
        a["active_hours"] = list(range(24))
    cfg["time_config"]["off_peak_hours"] = []
    cfg["event_config"]["initial_posts"] = [
        {"content": ad["text"], "poster_type": agents[i % len(agents)]["entity_type"],
         "poster_agent_id": agents[i % len(agents)]["agent_id"]}   # must be distinct per ad
        for i, ad in enumerate(ads)
    ]
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    _ok(c.post(f"{BASE}/api/simulation/start", headers=H, json={
        "simulation_id": sid, "platform": "twitter", "max_rounds": rounds, "force": True}))
    while True:
        s = _ok(c.get(f"{BASE}/api/simulation/{sid}/run-status", headers=H))
        if s.get("twitter_completed") or s["runner_status"] in ("completed", "failed", "stopped"):
            break
        time.sleep(4)

    posts, off = [], 0
    while True:
        d = _ok(c.get(f"{BASE}/api/simulation/{sid}/posts", headers=H,
                      params={"platform": "twitter", "limit": 200, "offset": off}))
        posts += d["posts"]; off += d["count"]
        if not d["count"] or off >= d.get("total", 0):
            break
    c.post(f"{BASE}/api/simulation/close-env", headers=H, json={"simulation_id": sid})

    out = {}
    for ad in ads:
        row = next((p for p in posts if p["content"] == ad["text"] and p["original_post_id"] is None), None)
        if not row:
            out[ad["id"]] = {"found": False}
            continue
        children = [p for p in posts if p["original_post_id"] == row["post_id"]]
        out[ad["id"]] = {
            "found": True, "post_id": row["post_id"],
            "likes": row["num_likes"], "dislikes": row["num_dislikes"], "shares": row["num_shares"],
            "reposts": sum(1 for p in children if not p.get("quote_content")),
            "quotes": [p["quote_content"] for p in children if p.get("quote_content")],
        }
    return out
```
(For Reddit, also call `/comments?platform=reddit&post_id=<id>` per ad, and use `platform:"reddit"` with `reddit_completed`.)

## UNVERIFIED items
- Actual wall-clock timings and token costs. Nothing was run.
- Zep credit cost per ingested chunk, and free-tier rate limits.
- Whether `post.num_reports` exists in camel-oasis 0.2.5. The schema was read from OASIS `main`.
- Whether agent_id equals OASIS `user_id` exactly.
- Whether Anthropic or other non-OpenAI models behind an OpenAI-compatible URL work for OASIS tool calls.
- Behaviour when one platform is disabled at `/create`.
- Whether editing `simulation_config.json` while the backend caches anything causes conflicts. The runner re-reads the file on each `/start`, which looks safe.
