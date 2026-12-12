# Gene bank (TuringDB)

> "Evolution forgets. Our studio doesn't."

`backend/genebank/turing.py: TuringGeneBank(data_dir, graph="darwin", host=None, port=6666)` implements the
`GeneBank` protocol (`backend/genebank/base.py`) on **TuringDB 3.1**. It runs embedded by default (no server).
Pass `host`/`port` to use a running `turingdb` server instead (native client; the queries are the same).
The event log (`runs/<id>/events.jsonl`) stays the source of truth. The bank is a versioned **mirror**
that remembers what happened to every gene in every run. Its win-rates feed the mutation priors.

All facts about TuringDB below were verified against the installed SDK (see `docs/research/turingdb.md`).

## Schema

| Node | Key | Main properties |
|---|---|---|
| `Run` | `id` | product, brand, parent_run_id, forked_from_generation (int, -1 = none), created_at (float) |
| `Brief` | `id` = `<run>:brief` | product, brand, audience_notes, brand_rules |
| `Brand` | `name` | |
| `Island` | `name` | shared across runs (UK, Japan, US) |
| `Generation` | `gid` = `<run>:<n>` | run_id, generation (int), commit (hash, filled in by the next change) |
| `Ad` | `id` | run_id, generation (int), island, origin, headline, script, species_name, status, **fate**, **fitness** (float, primary simulated score), cause, killed_by, rescued (bool), winner (bool) |
| `Gene` | `gid` = `key::normalised value` | key, value. **Shared across runs** (MERGE on gid), so stats add up over every run |
| `Reaction` | `rid` | ad_id, judge (SOURCE_LABELS text), judge_kind, score, quote, persona, provenance, **simulated** (bool), island, verdict |
| `Quote` | `qid` | text, persona, simulated |
| `CompetitorAd`, `Review` | `sid` | text, island, sentiment, source_url, source (`synthetic sample (offline)` for bundled data) |

Research memory (v2: the only human input is the idea; see CONTRACT §8):

| Node | Key | Main properties |
|---|---|---|
| `Idea` | `iid` = `idea_` + hash(normalised text) | text. Shared by every run that explores the same idea |
| `Source` | `sid` (= `Source.id`, `src_…`) | url, title, provider, island, snippet (≤300 chars, untrusted web text, display only), fetched_at, label |
| `Finding` | `fid` (= `Finding.id`, `fnd_…`) | island (`''` = all islands), category, text, provider, confidence (float), dropped (bool), run_id (last run that wrote it), **sourced** (bool), **label** (RESEARCH_PROVIDER_LABELS text, `UNSOURCED` when no source is cited) |
| `Competitor` | `cid` = `cmp_` + hash(name, island) | name, island, angle, provider, label |
| `IslandProfile` | `pid` = `<run>:<island>` | island, run_id, audience_notes, seasonal_context, cultural_notes, persona_hints (`; `-joined) |

`fate` takes one of these values:
- `survived`: alive or rescued after selection
- `finalist`
- `killed_predator`
- `culled`: killed by selection
- `vetoed`
- `pending`: not decided yet

Win-rates count `survived`/`finalist` as wins and `killed_predator`/`culled`/`vetoed` as losses.

Edges:
- `(Ad)-[:PARENT_OF {origin}]->(Ad)` (direction is parent → child)
- `(Ad)-[:HAS_GENE {mutated}]->(Gene)`
- `(Ad)-[:IN_GENERATION]->(Generation)`
- `(Ad)-[:ON_ISLAND]->(Island)`
- `(Ad)-[:SURVIVED_IN]->(Generation)`
- `(Ad)-[:EVALUATED_BY]->(Reaction)`
- `(Ad)-[:KILLED_BY]->(Reaction)`: the predator verdict that killed it
- `(Reaction)-[:CITES]->(Quote)`
- `(CompetitorAd|Review)-[:SIMILAR_TO {score, shared}]->(Gene)`: shared keywords

- `(Run)-[:EXPLORES]->(Idea)`
- `(Finding)-[:CITES]->(Source)` (no edge = unsourced finding)
- `(Finding)-[:ABOUT]->(Island)` (a finding with no island gets an edge to every island of the run)
- `(Competitor)-[:ACTIVE_IN]->(Island)`
- `(Run)-[:RESEARCHED {dropped}]->(Finding)`: `dropped` is per run (the node's `dropped` is the last value written)
- `(Ad)-[:INSPIRED_BY]->(Finding)`: from `Ad.inspired_by`, written with the ad's structure

Cross-idea memory (v3, CONTRACT §9: ONE shared graph `darwin` grows with every run of every idea):

| Node | Key | Main properties |
|---|---|---|
| `Lesson` | `lid` (= `Lesson.id`, `lsn_…`) | run_id, idea, island (`''` = across markets), polarity (`works`/`fails`), text, gene_key, gene_value (`''` = none), **wins**, **total** (Int), source (`llm_distilled`/`synthetic`: simulated-crowd evidence, never real people), created_at (float) |

`Run` and `Ad` also gain an `idea` property (the brief's idea), so cross-idea queries can count distinct ideas.
Every run now gets `(Run)-[:EXPLORES]->(Idea)` from its brief, researched or not (seed export still uses
the latest run that EXPLORES the idea **and** RESEARCHED a finding).

- `(Run)-[:LEARNED]->(Lesson)`
- `(Lesson)-[:ABOUT]->(Island)` (a global lesson gets an edge to every island of its run)
- `(Lesson)-[:EVIDENCED_BY]->(Ad)` (from `evidence_ad_ids`)
- `(Lesson)-[:ABOUT_GENE]->(Gene)` when `gene_key::norm(gene_value)` is an existing Gene gid
- `(Ad)-[:USED_LESSON]->(Lesson)` from `Ad.lessons_used`, written with the ad's structure (gen commit)
- `(Run)-[:RECALLED]->(Lesson)` from `prior_lessons_loaded` / `Run.prior_lessons` (lessons of earlier runs
  loaded at this run's start). A recalled lesson missing from the graph is created with `ON CREATE SET`
  (never overwrites the original, whose created_at drives recency).

These edges were added beyond the brief's list:
- `(Generation)-[:IN_RUN]->(Run)`
- `(Run)-[:FOR_BRIEF]->(Brief)`
- `(Brief)-[:OF_BRAND]->(Brand)`
- `(Run)-[:FORKED_FROM]->(Run)`
- `(Run)-[:RESEARCHED]->(Competitor)`, `(Run)-[:RESEARCHED]->(IslandProfile)`, `(IslandProfile)-[:ABOUT]->(Island)`

## Versioning model

- `record_event(ev)` only buffers in memory (fast, never touches the DB). The exception is `run_finished`, which flushes the tail of the run as one last change.
- `commit_generation(run, gen, island)` writes **one change per generation for all islands**:
  1. `new_change`
  2. `UNWIND $rows MERGE` for the nodes
  3. `COMMIT`
  4. `UNWIND $rows MATCH … MERGE` for the edges
  5. `CHANGE SUBMIT`
  6. `checkout()`

  It returns the HEAD hash. Later calls for the other islands of the same generation return **the same hash**, unless new data arrived in between; in that case they write a small extra change.
- `commit_research(run)` writes the research as **ONE change** before gen 0: the run's `research` dossier
  merged with everything `record_event` buffered from `research_*`, `brief_derived`, `human_drop_finding`
  and `human_approve_research` events. It writes only the Run/Brief/research nodes (no ads), stores the hash
  under `"research"` in the sidecar, and returns it. Calling it again with nothing new returns the same hash.
  A finding struck at the research gate *after* that commit is updated (node `dropped` + `RESEARCHED.dropped`)
  in the gen-0 change. If `commit_research` is never called, the buffered research goes out with gen 0.
- Whole flushes are serialised behind a per-bank lock, so `commit_research` racing `commit_generation` cannot
  write the same rows twice.
- Requests are chunked to stay under 600 KB (TuringDB's limit is 1 MiB per request).
- Hashes are stored in `<data_dir>/darwin_commits_<graph>.json` and on `Generation.commit`. `fork(run_id, gen, new_run_id)` looks the hash up and returns `fork:<new_run_id>@<hash>`.
- **Time travel:** `bank.ads_at(commit, run_id)` runs `checkout(change="main", commit=hash)`, then the query, then `checkout()`. `bank.diff_commits(old, new)` diffs client-side, because TuringDB has no diff primitive.
- **Disk:** TuringDB pre-allocates 1–4 MB per property file in each data part. One generation therefore costs **about 120–200 MB on disk**, and a 3-generation run costs about 0.5 GB. Reset with `rm -rf .turingdb` (with the backend stopped).
- **One embedded engine per process** (verified: a second `TuringDB(type="embedded")` raises *"Could not initialize system event handler"*). Banks share the engine per data dir, and several graphs can live in one engine (the tests use one graph per test). The data dir is **exclusively locked**: the backend, `backfill_genebank.py` and a `turingdb` server cannot use the same dir at the same time.
- Every DB call goes through one `threading.Lock` and `asyncio.to_thread`. No public coroutine raises. On failure they behave as follows:
  - priors returns `{}`
  - commit returns `local:<run>:<gen>:<island>`
  - query returns `{rows: [], error}`

- `commit_lessons(run, lessons)` writes the lessons as **ONE change** (plus anything else of the run still
  buffered), stores the hash under `"lessons"` in the sidecar and is idempotent. `record_event` buffers
  `lessons_learned` (and flushes if a lesson is new, so a lessons event alone still lands), `prior_lessons_loaded`
  (RECALLED) and `ad_born.lessons_used`.

## Cross-idea memory API (v3)

```python
await bank.commit_lessons(run: Run, lessons: list[Lesson]) -> str            # commit hash / mem-lessons-… / local:<run>:lessons
await bank.prior_lessons(islands: list[str], idea: str, exclude_run_id: str | None = None, limit: int = 12) -> list[Lesson]
await bank.cross_idea_stats(island: str) -> {gene_key: [{value, win_rate, n, wins}]}
await bank.graph(scope: "all" | "idea" | "run" = "all", run_id: str | None = None, limit: int = 400) -> dict
```

`prior_lessons` (shared ranking `base.rank_lessons`, both banks): lessons of **other** runs
(`run_id != exclude_run_id`) about one of `islands` or global. Score = evidence strength
`|(wins+1)/(total+2) − 0.5| · 2 · log(1+total) + 0.05` × island match (1.0, global 0.8) × recency
(`0.5 + 0.5·exp(−age_h/72)`) × 0.9 if it is the same idea (prefer transfer). Near-identical texts (token
Jaccard ≥ 0.8) are deduped, keeping the best. Each Lesson carries `evidence_ad_ids` from EVIDENCED_BY.

`cross_idea_stats(island)`: `CROSS_IDEA_STATS_CYPHER` aggregates decided ads × genes for `TRANSFER_KEYS`
(`emotion`, `format`, `audience_lens`) over every run/idea; Python merges values by normalised text
(lowercase, punctuation stripped). `win_rate` = raw wins/n; sorted by smoothed `(wins+1)/(n+2)` then n; top 8 per key.

`graph(...)` payload (the Gene bank tab):

```json
{"nodes": [{"id": "Ad:ad_123", "type": "Ad", "label": "Headline (Species)", "props": {...}}],
 "edges": [{"source": "Ad:ad_123", "target": "Gene:emotion::nostalgic", "type": "HAS_GENE"}],
 "cypher": "MATCH …;\nMATCH …", "ms": 15.8, "backend": "turingdb",
 "counts": {"Ad": 72, "Gene": 58, ...}, "edge_counts": {"HAS_GENE": 563, ...},
 "scope": "all", "run_id": "", "runs": ["run_…"], "limit": 400, "truncated": false}
```

- Node ids are `<Type>:<key>` with the keys of the schema (`Run:run_…`, `Idea:idea_…`, `Lesson:lsn_…`,
  `Finding:fnd_…`, `Source:src_…`, `Competitor:cmp_…`, `Ad:ad_…`, `Gene:emotion::nostalgic`, `Island:UK`,
  `IslandProfile:<run>:<island>`). Labels: ad headline (species), `works|fails: lesson text`, finding/idea text,
  source title, competitor name, island name, `key: value` for genes. `props` are the node's properties
  (strings truncated to 300 chars). Every edge endpoint is in `nodes`; `counts` counts node types.
- Edge types: EXPLORES, LEARNED, RECALLED, RESEARCHED, FORKED_FROM, ABOUT, EVIDENCED_BY, ABOUT_GENE,
  USED_LESSON, INSPIRED_BY, HAS_GENE, PARENT_OF, ON_ISLAND, CITES, ACTIVE_IN, plus the derived **IN_RUN**
  (Ad → Run, from `Ad.run_id`; the stored path goes through the hidden Generation node).
- Scope `run`: that run, its idea, learned + recalled lessons, research, **all** its ads (dead too).
  `idea`: every run that EXPLORES the same idea, surviving/finalist ads + lesson evidence. `all`: the 40 newest
  runs, all ideas, lessons, surviving/finalist ads + lesson evidence ads. Budgets (share of `limit`): lessons 18%,
  ads 28% (35% in run scope), findings 14%, sources 6%, competitors 4%, profiles 3%, then genes (lesson genes
  first, then transferable keys and most-shared values; in all/idea scope only genes shared by 2+ shown ads).
  `limit` is clamped to 20..2000.
- `cypher` lists the statements actually run (node selection, then one edge query per type among the selected
  ids); `ms` is their summed engine time. On real logs (2 runs, 120 ads) a graph takes ~15-40 ms.
- `TuringGeneBank.graph` is the coroutine; the graph **name** attribute is now `graph_name`
  (`TuringGeneBank(dir, graph=other_bank.graph)` is still accepted for old callers).

## Queries

`await bank.query(name, cypher=None)` returns `{name, title, cypher, rows: [dict], ms, backend: "turingdb"}`. The named queries are:

| name | what it shows |
|---|---|
| `hooks_japan_not_uk` | hooks that survived in Japan but died in the UK, across every run (the "big query") |
| `top_genes_by_island` | gene values by win-rate per island (n ≥ 2) |
| `deadliest_claims` | claim genes most often killed by predators, with the predators' reasons |
| `lineage_of_winner` | ancestors of the fittest finalist/survivor via `PARENT_OF*1..12` |
| `graveyard` | every dead ad and its cause |
| `family_tree` | parent → child edge list |
| `winning_insights` | research findings whose INSPIRED_BY ads survived, per island, with wins/total/win_rate/runs (every run) |
| `insights_by_island` | every finding per island (category, provider, sourced, dropped) and how many ads it inspired |
| `lessons_by_island` | every Lesson (island `''` = global, polarity, text, gene, wins/total, idea, run, source) with its evidence-ad count |
| `cross_idea_genes` | emotion/format/audience_lens values per island with wins, n, win_rate, distinct runs and ideas (n ≥ 2) |

`query("custom", cypher)` passes the Cypher through **read-only**. A query is refused if it contains a write keyword (CREATE/MERGE/SET/DELETE/CHANGE/COMMIT/…) outside a string or property name. For example `AS commit` is refused, so use another alias.

`priors(island, audience=None, limit=8)` returns `{gene_key: [{value, win_rate, n}]}`. It aggregates over every run, sorted by win_rate then n. If `audience` is given, it keeps only ads whose `audience_lens` gene contains that text. If that leaves nothing, it falls back to all ads on the island.

`prior_insights(island, limit=8)` returns `[{text, category, island, provider, provider_label, fid, wins,
total, win_rate}]` across **every run**: for findings that inspired decided ads on that island, `wins` counts
ads that `survived`/became `finalist`, `total` counts every decided ad (losses: killed/culled/vetoed;
`pending` ads are ignored). Rows with the same normalised text (same insight found by another run) are merged.
The win rate is raw `wins / total` (not smoothed), sorted by win_rate, wins, total. Losers are included, so the
caller can show "did not work" too. Cypher: `PRIOR_INSIGHTS_CYPHER` in `backend/genebank/base.py`.

`export_seed_material(brief, island)` now starts with the research of the **latest run that EXPLORES
`brief.idea`**: the island's profile, its non-dropped findings as `- [fnd_id] (category) text [provider label]`
(so the seeding LLM can cite ids in `inspired_by`), competitors with their angles, then "Prior insights"
(worked / did not work). Then reviews, competitor ads and winning genes as before.

`diff_islands(run_id, a, b)` takes the run's latest generation and finds the dominant gene values per key for each island (living ads; if an island was wiped out, its whole population). It returns `{a, b, run_id, generation, genes: {key: {a_top, b_top, a_counts, b_counts, split}}, cypher, params, ms}`. `split` is true when the most common values on the two islands do not overlap.

## Showing the family tree in the TuringDB visualizer

```bash
scripts/turingdb_viz.sh start   # snapshots .turingdb -> /tmp/darwin-turingdb-viz, starts server + UI
# -> TuringDB visualizer: http://127.0.0.1:8099/   (graph: darwin)
scripts/turingdb_viz.sh stop
```

1. Open the URL and pick the graph **darwin** at the top right.
2. Paste one of these into the query box:

   ```cypher
   // Family tree of the finalists (every ancestor path)
   MATCH p = (a:Ad)-[:PARENT_OF*1..12]->(w:Ad) WHERE w.fate = 'finalist' RETURN p
   ```

   ```cypher
   // Whole family tree of one run (replace the run id)
   MATCH (a:Ad)-[e:PARENT_OF]->(c:Ad) WHERE a.run_id = 'run_124948_2c83' RETURN a, e, c
   ```

   ```cypher
   // Genes shared between the islands: Ad -> Gene star around the hooks
   MATCH (i:Island)<-[:ON_ISLAND]-(a:Ad)-[:HAS_GENE]->(h:Gene) WHERE h.key = 'hook' RETURN i, a, h LIMIT 200
   ```

3. Click a node to inspect it, and double-click to expand its neighbours.

The UI shows a **snapshot**: re-run `start` to refresh it. All three queries were checked against the server; the visualizer itself was only checked for an HTTP 200, not rendered in a browser.

To keep the live backend and the UI on the same data, run the server on the real dir and point the app at it with `TuringGeneBank(None, host="127.0.0.1", port=6677)` (native mode, tested).

## Backfill

```bash
.venv/bin/python scripts/backfill_genebank.py            # all runs/*/events.jsonl -> .turingdb (backend stopped!)
.venv/bin/python scripts/backfill_genebank.py --dry-run | --force | --data-dir DIR --runs-dir DIR
```

The backfill writes one change per run and is idempotent (MERGE by ids). Runs already present are skipped unless you pass `--force`.

Backfill also reads v3 `lessons_learned` (Lesson nodes) and `prior_lessons_loaded` (RECALLED edges); logs are
ingested oldest first (file mtime). Backfill reads v2 logs' research events too (they flow through the same buffer), so old runs gain
Idea/Finding/... nodes and INSPIRED_BY edges in their single per-run change.

## Memory fallback

`MemoryGeneBank` (runs/genebank.json) mirrors all of the above in Python: `data["research"][run_id]` holds the
idea, islands, sources, findings, competitors and profiles; ads keep `inspired_by`. `prior_insights`,
`winning_insights` and `insights_by_island` return the same row shapes (named queries show the TuringDB
Cypher as pseudo-cypher) and the same raw win rates, because a memory fate is `win` when selection
keeps the ad, it is rescued or it becomes a finalist, and `loss` when it is killed, culled or vetoed. `ResilientGeneBank`
exposes `commit_research` (always also written to the memory shadow) and `prior_insights` with the usual fallback.
v3: `data["lessons"]` (lid → lesson row), `data["recalled"]` (run → lids), `data["runs"]` (run → idea, islands,
created_at); ads keep `lessons_used`, `headline`, `species_name`. `commit_lessons`, `prior_lessons`,
`cross_idea_stats`, `graph` and the two new named queries return the same shapes (graph `backend: "memory"`,
pseudo-cypher). `ResilientGeneBank.commit_lessons` always writes the memory shadow too.

## Tests

`.venv/bin/python -m pytest tests/test_turing.py` uses a real embedded TuringDB in a temp dir and finishes in about 2 s. It covers:
- two generations, each a single change with one hash for all islands
- priors
- time travel to gen 0
- fork
- diff_islands split
- the named queries
- seed docs, SIMILAR_TO and export
- the event path, KILLED_BY and CITES
- idempotent re-ingest
- chunked bulk writes

`tests/test_genebank_research.py` (about 1 s):
- commit_research as one change, with every node and edge and the honesty labels
- a drop after the commit
- INSPIRED_BY from two generations, then prior_insights win rates
- winning_insights / insights_by_island
- export with research
- event-ingest (backfill) parity with the memory bank
- the Resilient fallback

`tests/test_genebank_lessons.py` (about 3 s): two runs with different ideas → gen commits + commit_lessons as one
change (all Lesson edges incl. USED_LESSON/RECALLED), prior_lessons for run 2 returns run 1's lessons (own
excluded, other islands excluded, duplicates merged), cross_idea_stats merges value spellings across ideas,
the two named queries, graph all/run/idea/limit consistency (every edge endpoint present, counts match),
event-ingest (backfill) parity with the memory bank (prior_lessons, stats, named queries, graph ids/edges),
memory persistence and the Resilient fallback.

Both test files open the single embedded engine in conftest's `TURINGDB_DIR` (session temp dir, removed at
exit). Every commit costs 100+ MB in a tmpfs `/tmp`, so do not mkdtemp engines that never get cleaned up.
