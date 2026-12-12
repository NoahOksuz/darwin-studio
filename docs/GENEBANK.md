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

These edges were added beyond the brief's list:
- `(Generation)-[:IN_RUN]->(Run)`
- `(Run)-[:FOR_BRIEF]->(Brief)`
- `(Brief)-[:OF_BRAND]->(Brand)`
- `(Run)-[:FORKED_FROM]->(Run)`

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
- Requests are chunked to stay under 600 KB (TuringDB's limit is 1 MiB per request).
- Hashes are stored in `<data_dir>/darwin_commits_<graph>.json` and on `Generation.commit`. `fork(run_id, gen, new_run_id)` looks the hash up and returns `fork:<new_run_id>@<hash>`.
- **Time travel:** `bank.ads_at(commit, run_id)` runs `checkout(change="main", commit=hash)`, then the query, then `checkout()`. `bank.diff_commits(old, new)` diffs client-side, because TuringDB has no diff primitive.
- **Disk:** TuringDB pre-allocates 1–4 MB per property file in each data part. One generation therefore costs **about 120–200 MB on disk**, and a 3-generation run costs about 0.5 GB. Reset with `rm -rf .turingdb` (with the backend stopped).
- **One embedded engine per process** (verified: a second `TuringDB(type="embedded")` raises *"Could not initialize system event handler"*). Banks share the engine per data dir, and several graphs can live in one engine (the tests use one graph per test). The data dir is **exclusively locked**: the backend, `backfill_genebank.py` and a `turingdb` server cannot use the same dir at the same time.
- Every DB call goes through one `threading.Lock` and `asyncio.to_thread`. No public coroutine raises. On failure they behave as follows:
  - priors returns `{}`
  - commit returns `local:<run>:<gen>:<island>`
  - query returns `{rows: [], error}`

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

`query("custom", cypher)` passes the Cypher through **read-only**. A query is refused if it contains a write keyword (CREATE/MERGE/SET/DELETE/CHANGE/COMMIT/…) outside a string or property name. For example `AS commit` is refused, so use another alias.

`priors(island, audience=None, limit=8)` returns `{gene_key: [{value, win_rate, n}]}`. It aggregates over every run, sorted by win_rate then n. If `audience` is given, it keeps only ads whose `audience_lens` gene contains that text. If that leaves nothing, it falls back to all ads on the island.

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
