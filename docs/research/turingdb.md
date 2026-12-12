# TuringDB: research note for Darwin Studio

Researched 2026-12-12. Tested `turingdb==3.1` (PyPI) on Linux x86_64 (Manjaro, kernel 6.18), Python 3.12 venv made with uv.

**Verdict:** embedded mode works on Linux x86_64 with no server. Writes, commits, time travel and persistence all work. Use TuringDB as a **mirror and lineage/time-travel view**. Keep our own JSON/SQLite store as the source of truth (reasons in section 10).

---

## 1. Sources read

- `https://docs.turingdb.ai/llms.txt`: **this file does not exist.** The site is a Vite SPA and sends `index.html` for every path. `llms-full.txt`, `sitemap.xml` and `robots.txt` do the same. I got the docs by downloading the page chunks the SPA loads and pulling their text out:
  - `https://docs.turingdb.ai/assets/index-BsjVkuu5.js` (route table)
  - Pages, all under `https://docs.turingdb.ai/assets/`:
    - `quickstart-*.js`
    - Python SDK: `get_started-ByoMjJi_.js`, reference `reference-DZ62Sbph.js`
    - JS SDK: `get_started-C7XMDrbO.js`, reference `reference-BQl1mNpL.js`
    - `versioning_system-*.js`, `time_travelling-*.js`
    - `create_change-*.js`, `submit_change-*.js`, `list_changes-*.js`
    - `create_graph-*.js`, `load_graph-*.js`, `snapshots-*.js`
    - `cypher_subset-*.js`, `writing-*.js`, `procedures-*.js`, `commands-*.js`
    - `troubles-*.js`, `claude-skill-*.js`, `shortest-path-*.js`
  - The matching doc routes are `/quickstart`, `/pythonsdk/get_started`, `/pythonsdk/reference`, `/concepts/versioning_system`, `/graph_dev/time_travelling`, `/graph_dev/create_change`, `/graph_dev/submit_change`, `/graph_dev/list_changes`, `/query/cypher_subset`, `/query/writing`, `/query/procedures`, `/commands`, `/troubles/troubles`, `/claude-skill` and `/shortest-path`.
- `https://raw.githubusercontent.com/turing-db/turingdb-skills/main/README.md`
- `https://api.github.com/repos/turing-db/turingdb` (license: "Other". The LICENSE file says **Business Source License 1.1** plus the TuringDB Enterprise License.)
- `https://raw.githubusercontent.com/turing-db/turingdb/main/LICENSE`
- The installed SDK source in `site-packages/turingdb/`: `turing_db.py`, `embedded_client.py`, `_cypher_helpers.py`.

## 2. Install

```bash
uv add turingdb            # or: pip install turingdb   (docs: turingdb>=3.1)
```

- The wheel is about 550 MB installed. It contains:
  - the server binary `turingdb/bin/turingdb` (154 MB)
  - `turingdb/bin/turing-parquet` (109 MB)
  - the embedded extension `_turingembedded.cpython-312-x86_64-linux-gnu.so` (154 MB)
- It also pulls in heavy dependencies: pandas 3, numpy, boto3, auditwheel, delocate, patchelf.
- Installing the wheel puts `turingdb` and `turing-parquet` on the venv's PATH.
- Docs also list `curl https://install.turingdb.ai | bash` as a standalone installer. I did not run it.
- The Docker image is **UNVERIFIED**. The docs pages I read do not mention one.

## 3. Python SDK: verified signatures (from `inspect` on 3.1)

```python
from turingdb import TuringDB, TuringDBException, Point   # also BinaryClient, EmbeddedClient, __version__
TuringDB(type: Literal["native","embedded"]="native", host=..., data_dir=..., port: int|str|None=None, token: str|None=None)
```

Constructor rules:
- `type="native"` (the default) connects to a server, default `localhost:6666`. `host` must be a hostname, not a URL.
- `type="embedded"` runs the engine in-process and takes `data_dir` (use an absolute path; the default is `$HOME/.turing`).
- Passing `host` or `token` with embedded raises an error. Passing `data_dir` with native also raises an error.
- **The prompt's claim `from turingdb import TuringDB; TuringDB(type="embedded", ...)`, `create_graph` and `set_graph` is CONFIRMED.**

Methods (all on `TuringDB`):

| Method | Notes |
|---|---|
| `create_graph(name) -> DataFrame` | Runs `CREATE GRAPH name`. Returns a `graphName` column. |
| `load_graph(name, raise_if_loaded=True)` | Runs `LOAD GRAPH name`. Raises `TuringDBException("GRAPH_ALREADY_EXISTS")` if the graph is already loaded and `raise_if_loaded=True`. |
| `list_available_graphs() -> list[str]` | Graphs on disk. |
| `list_loaded_graphs() -> list[str]` | Graphs in memory. |
| `set_graph(name)`, `get_graph()` | Client-side context. |
| `is_graph_loaded()` | Checks the current graph. |
| `query(cypher, query_parameters: dict \| None = None) -> pandas.DataFrame` | |
| `query_raw(cypher, params=None) -> dict` | Shape: `{"data": {col: [values]}, "dtypes": {col: "String"\|"Double"\|...}, "time": ms}` |
| `new_change() -> int` | Runs `CHANGE NEW` and **switches the client onto the change automatically**. Raises if the client is not on main/HEAD: "Cannot create a new change while working on one". |
| `checkout(change: int \| "main" = "main", commit: str = "HEAD")` | Non-HEAD commits are lazily loaded (`LOAD COMMIT`). |
| `set_change(change)`, `set_commit(commit)` | |
| `get_query_exec_time()`, `get_total_exec_time()` | Milliseconds. |
| `reconnect()`, `try_reach(timeout)`, `warmup(timeout)` | No-ops in embedded mode. |
| `s3_connect(...)`, `transfer(src, dst)` | Native only. Embedded raises. |

Properties: `current_graph`, `current_change` (`"main"` or the id as a string), `current_commit` (`"HEAD"` or a hash).

### Result format (verified)

`query()` always returns a `pandas.DataFrame`. Write queries return an empty DataFrame.

| Cypher type | pandas dtype |
|---|---|
| String | `string` |
| Int64 / UInt64 | `Int64` / `UInt64` |
| Double | `float64` |
| Bool | `boolean` |
| DateTime | `datetime64[us, UTC]` |
| List / Map | `object` (Python list / dict) |
| Embedding | `float32` |

- `RETURN n` returns the **native node id** (UInt64), not a node object.
- `RETURN e` returns the edge id.
- `RETURN p` (a path) returns the id list `[node, edge, node]`.
- To get the data, use `properties(n)`, a map projection `n {.a, .b}`, or `labels(n)` / `type(e)`. All of these were verified.
- Column names are the literal expression text (`"a.cid"`, `"n {.cid, .fitness}"`). Use `AS` aliases.

### Parameters (verified)

- Written `$name`; passed as a `dict`.
- Python value to Cypher type:
  - str, int, float, bool and None map directly
  - list and tuple become List
  - dict becomes Map
  - tz-aware `datetime` becomes DateTime
  - `timedelta` becomes Duration
- Parameters also work for labels and edge types: `MATCH (n:$label)`, `[r:$type]`.
- They do **not** work in `SKIP`/`LIMIT` ("Unsupported expression in SKIP/LIMIT: PARAMETER") or in `VECTOR SEARCH`.
- numpy int64 is rejected; call `.tolist()` or `int()` first.
- Query text plus parameters are limited to 1 MiB per request ("The query parameters exceed 1048576 bytes").
- `UNWIND $rows AS r CREATE ...` is the documented bulk-write pattern.

### Errors

Everything raises `TuringDBException("<STATUS>: <message>")`. The statuses are:
- `PARSE_ERROR`, `ANALYZE_ERROR`, `PLAN_ERROR`, `EXEC_ERROR`
- `GRAPH_NOT_FOUND`, `CHANGE_NOT_FOUND`, `COMMIT_NOT_FOUND`, `COMMIT_NOT_LOADED`

## 4. Versioning: exact calls

Concepts (docs):
- **main** is the canonical history.
- A **change** is an isolated branch. Changes have integer ids (0, 1, 2, ...).
- A **commit** is a snapshot with a hex hash.
- **HEAD** is the tip.
- Every write (`CREATE/MERGE/SET/REMOVE/DELETE`) **must** run inside a change. Otherwise you get `EXEC_ERROR: Cannot perform CREATE outside of a write transaction.` (verified)

| Action | Python SDK | Cypher / shell |
|---|---|---|
| New branch | `ch = client.new_change()` (already switches) | `CHANGE NEW` (returns the `changeID` column) / shell `change new`, then `checkout change-<id>` |
| Switch to a change | `client.checkout(change=ch)` or `client.set_change(ch)` | |
| Commit inside a change | `client.query("COMMIT")` | `COMMIT`. Makes earlier writes visible to the next query, e.g. `MATCH` after `CREATE`. |
| Merge into main | `client.query("CHANGE SUBMIT")`, then `client.checkout()` | `CHANGE SUBMIT` (also commits pending writes) |
| Discard a change | `client.query("CHANGE DELETE")` | |
| List open changes | `client.query("CHANGE LIST")` → `changeID` column | |
| History | `client.query("CALL db.history()")` → `commit` (string, HEAD suffixed with `(HEAD)`), `nodeCount`, `edgeCount`, `partCount` | `CALL db.history() YIELD \`commit\`` (`commit` needs backticks) |
| Describe a commit | `client.query("CALL db.describeCommit('<hash>')")` → `nodeCount`, `edgeCount`, `partCount` | |
| Time travel | `client.checkout(change="main", commit="<hash>")` or `set_commit("<hash>")` | `LOAD COMMIT '<hash>'` (lazy loading); shell `checkout <hash>` |
| Back to the tip | `client.checkout()` | |
| **Diff between branches or commits** | **NOT AVAILABLE** | See the note below. |

There is no diff feature in the docs or in `CALL db.procedures()`. These were tried:
- `CHANGE DIFF` gives `PARSE_ERROR ... unexpected ID, expecting SUBMIT or DELETE or LIST or NEW`.
- `DIFF` gives `PARSE_ERROR`.
- `CALL db.diff()` gives `ANALYZE_ERROR: Function 'db.diff' does not exist`.

**To diff, run the same query at two commits (or on a change vs main) and compare the DataFrames in Python.** This was verified to work: `set_change("main")` while a change is open shows main's data (2 nodes) while the change shows 3.

Full procedure list (verified via `CALL db.procedures()`):
- `db.labels`, `db.propertyTypes`, `db.edgeTypes`
- `db.history`, `db.describeCommit`, `db.procedures`, `db.showIndexes`
- `db.hierarchicalLabelCounts`, `db.listNodes`, `db.getEdges`, `db.getNodes`, `db.getNodeEdges`
- `gnn.neighbourhoodSample`, `gnn.graphSAGE`

## 5. Cypher subset (docs `/query/cypher_subset`, spot-checked)

- **Reading:**
  - `MATCH`, `OPTIONAL MATCH`, `WHERE`, `WITH`, `RETURN [DISTINCT]`, `ORDER BY`, `SKIP`, `LIMIT`, `UNWIND`, `UNION [ALL]`, `LOAD CSV`
  - Label expressions `:A|B`, `:!A`, `:A&B`
  - Variable-length paths `*1..3` and quantified paths `->+`, `{2,4}`
  - `CASE`, list comprehensions, `reduce`, `exists()`, map projection
- **TuringDB extras:** `NEXT` (chaining), `WHEN ... THEN ... ELSE`.
- **Aggregations:** `count`, `sum`, `avg`, `min`, `max`, `collect`, `stDev`, `stDevP`, `percentileCont`, `percentileDisc`, `DISTINCT`. Verified: `count`, `avg`, `max` and `collect`.
- **Subqueries:** `EXISTS {}`, `COUNT {}`, `COLLECT {}`, `CALL {}`, `OPTIONAL CALL {}`.
- **Writing:** `CREATE`, **`MERGE` with `ON CREATE` / `ON MATCH`** (verified), `SET`, `SET n = {...}`, `SET n += {...}`, `REMOVE`, `DELETE`, `DETACH DELETE` (verified), `FOREACH`.
- **Parameters:** yes (verified).
- **Shortest path uses non-standard syntax.** `shortestPath(sourceSet, targetSet, edgePropName, distVar, pathVar)` comes after `MATCH`, for example:
  `MATCH (n{name:"A"}),(m{name:"B"}) shortestPath(n, m, distance, dist, path) RETURN dist, path`
  - The Neo4j form `MATCH p = shortestPath((a)-[*]->(b))` fails with `PARSE_ERROR ... unexpected SHORTESTPATH, expecting OPAREN`.
- **Differences from Neo4j:**
  - Only one statement per request (no `;`).
  - Every node and edge needs at least one label or type.
  - Labels are set at creation only.
  - **Property types are global per graph.** Verified: after `cid` was a String, `CREATE (:Concept {cid: 5})` fails with `ANALYZE_ERROR ... types 'String' and 'Integer' are incompatible`.
  - Use `id(n)` / `elementId(n)` for ids; `WHERE n = 0` looks up by native id (verified).
  - Write patterns are single-hop. Edges are directed.
  - `rand()`, `date()`, `timestamp()` and `type()` may not exist: the troubles page lists `Function 'X' does not exist`. However, `type(e)` **did** work in my test.
- **Other features:** vector indexes (`CREATE VECTOR INDEX <name> WITH DIMENSION <n> METRIC <COSINE|EUCLID>`, `VECTOR SEARCH IN <index> FOR <k> (<vec>) YIELD ids`), `EXPLAIN`, `LOAD JSONL/GML/PARQUET/CSV`.

## 6. Server, CLI and visualizer (verified)

```bash
turingdb                                   # interactive shell plus server, port 6666, dir ~/.turing
turingdb start -demon -p 6677 -i 127.0.0.1 -turing-dir /abs/dir -load lineage
turingdb start -demon -ui -ui-port 8099    # built-in visualizer (default 8080)
turingdb stop -turing-dir /abs/dir
TURINGDB_AUTH_TOKEN=s3cret turingdb start -demon -auth-on   # then TuringDB(..., token="s3cret")
```

Other flags: `-in-memory`, `-reset-default`, `-no-vector-mmap`.

- **Server mode:** worked. The native client against `-p 6677` ran the same script with the same results.
- **Logs:** `<turing-dir>/logs/turingdb.log`.
- **Wire protocol:** the HTTP endpoint `/query` speaks a **binary** protocol, not JSON. A raw `curl` POST returned binary bytes. Use the SDKs: Python `TuringDB`, or JS `npm install turingdb` with `new TuringClient({url: "http://host:port/query", graph})`, `query()` and `queryData()`.
- **Visualizer:** `-ui` serves the "Turing app" SPA at `http://127.0.0.1:<ui-port>/` (HTTP 200 verified). Per the docs you pick the graph at top right, search nodes or type Cypher, click a node to inspect it and double-click to expand neighbours.
  - The visualizer **needs the server process.** The embedded mode has no UI.
  - I did not test it in a browser beyond the HTTP 200.
  - Whether it can show a past commit or a change is **UNVERIFIED**.
- **Lock:** a data dir is exclusively locked. Opening embedded on a dir the server holds fails with `RuntimeError: Could not acquire lock file: Lock file error: Already locked (by process 16847)`. So you can **either** use embedded in FastAPI **or** run the server plus UI on that dir, not both at once.
  - For a demo with the visualizer: run the daemon and use `type="native"` from FastAPI. The query API is identical.

## 7. Claude Code skill

- Install: `npx skills add https://github.com/turing-db/turingdb-skills`, or `cp -r turingdb ~/.claude/skills/`.
- Use: `/turingdb <task>`.
- It targets TuringDB 3.1. Its modules are `SKILL.md`, `startup.md`, `querying.md`, `writing.md`, `importing.md`, `algorithms.md` and `introspection.md`, covering startup, querying, writing, importing, algorithms (shortest path, vector search) and introspection (schema, versioning, SDK).
- Not installed here. I only read the README.

## 8. What I ran (embedded, Linux x86_64, py3.12)

Script: `/tmp/claude-1000/s/100571603512/scratchpad/tools/tdb/try_embedded.py` and `try2.py`. Logs: `/tmp/claude-1000/s/100571603512/scratchpad/research/turingdb/run1.log`, `run2.log`.

**What worked:**
- Construct an embedded client (~65 ms).
- `create_graph`, `set_graph`, `new_change`.
- `CREATE` of 2 nodes plus 1 edge with parameters, then `COMMIT`.
- `MATCH` inside the change, then `CHANGE SUBMIT` (~35-45 ms), then `checkout()`.
- `db.history`, a second change with `MERGE` plus `SET`, isolation between the change and main, `describeCommit`, `checkout(commit=...)` to every historical commit with correct data at each one, `EXPLAIN`, variable-length paths, list and map properties, and `DETACH DELETE`.
- Queries take about 1-3 ms each.
- **Persistence works:** a new process with the same `data_dir` sees all graphs and commits after `load_graph`.

**Gotchas found:**

1. **Each change submit creates 2 commits.** One holds the data; then an empty commit is added on submit. `db.history()` `nodeCount`/`edgeCount` are **per-commit deltas, not totals**. The first commit is an empty root.
2. **Big disk footprint:** about **11 MB per commit** (pre-allocated 2 MB segment files), so about 22 MB per submitted change. My 10-commit toy graph used 228 MB. Batch a whole GA generation into **one** change.
3. **After restarting the process, the graph is "on disk but not loaded".**
   - Call `client.load_graph(name, raise_if_loaded=False)` **before** `set_graph(name)`.
   - If you call `set_graph` first, both `load_graph` and `is_graph_loaded` fail with `GRAPH_NOT_FOUND: Graph 'lineage' is on disk but not loaded - use LOAD GRAPH lineage to load it`, because the helper runs `LIST GRAPH` against the not-loaded current graph.
4. **No conflict detection for property SETs.** Changes A and B both did `SET` on the same node's `fitness`. B was submitted first, then A was submitted **successfully**, and the last writer won.
   - The docs say a submit may fail with "This change attempted to update Node 0 (...) which has been modified on main." That error was not triggered for SET. It probably applies to deletes or structure changes: **UNVERIFIED**.
5. After a submit the change id is gone: a later `CHANGE DELETE` gives `CHANGE_NOT_FOUND: Change '2' does not exist`.
   - Change ids restart from 0 in a new process.
   - Open (unsubmitted) changes are probably lost on restart: **UNVERIFIED**.
6. `new_change()` raises if the client is still on a change. Always `checkout()` after `CHANGE SUBMIT`.
7. **Possible bug:** at the empty root commit, `MATCH (n:Concept) RETURN n.cid, n.fitness` returned **one all-null row** instead of zero rows, at a point where the label did not exist yet. With `OPTIONAL MATCH ... ORDER BY` it returned 0 rows. Guard against null rows.
8. Thread safety of the embedded engine under concurrent FastAPI requests is **UNVERIFIED**. The client keeps graph/change/commit state on the object, so a shared client plus async handlers would race. Use a single client behind an `asyncio.Lock` / threading lock, or run TuringDB calls in a single worker thread.
9. `uv pip install turingdb` worked immediately. No build step was needed (manylinux wheel for cp312 x86_64).

## 9. Pricing, limits and license

- **Pricing:** the Community version is free and open source (GitHub `turing-db/turingdb`, BSL 1.1 plus an Enterprise License for some files). There are no API keys or rate limits locally. Cloud or enterprise pricing is **UNVERIFIED** (not in the pages read).
- **Limits:** 1 MiB per request (query plus parameters); 64 MiB binary packet payload.
- **Version matching:** client and server versions must match. A 3.1 SDK talking to an older server fails with protocol errors (troubles page).
- **Env var:** `TURINGDB_AUTH_TOKEN`, used only with `-auth-on` (server and Python SDK).

## 10. Recommendation for Darwin Studio

Do **not** make TuringDB the primary store. Keep the **local JSON/SQLite source of truth** (concepts, scores, generation records) and **mirror** each finished generation into TuringDB as one change:
- `new_change`
- `UNWIND $rows MERGE` for nodes, `UNWIND $edges` for edges
- `CHANGE SUBMIT`
- record the HEAD hash per generation in SQLite

Then use TuringDB for:
- lineage queries (ancestor paths with `*1..N`)
- "time travel to generation N" (`checkout(commit=hash_of_gen_N)`)
- the `-ui` visualizer in the demo
- the sponsor/tech story

Reasons:
- disk bloat per commit (about 11 MB)
- no diff primitive
- silent last-writer-wins on SET
- global property typing (a schema change can hard-fail writes)
- the load-before-set restart quirk
- an exclusive dir lock (no UI while embedded)
- unknown thread safety
- a 550 MB dependency

All of these make it risky as the only copy of hackathon data. If TuringDB breaks, the app should degrade to the SQLite view.

## 11. Minimal adapter (tested patterns)

```python
# pip install turingdb   (3.1)
import os, threading
from turingdb import TuringDB, TuringDBException

class LineageGraph:
    def __init__(self, data_dir: str, graph: str = "darwin", host: str | None = None, port: int = 6666):
        # embedded by default; pass host to use a `turingdb start -demon -ui` server instead (needed for the visualizer)
        self.c = (TuringDB(host=host, port=port, token=os.getenv("TURINGDB_AUTH_TOKEN"))
                  if host else TuringDB(type="embedded", data_dir=os.path.abspath(data_dir)))
        self.lock = threading.Lock()
        with self.lock:
            if graph in self.c.list_available_graphs():
                self.c.load_graph(graph, raise_if_loaded=False)   # BEFORE set_graph
            else:
                self.c.create_graph(graph)
            self.c.set_graph(graph)

    def commit_generation(self, gen: int, concepts: list[dict], edges: list[dict]) -> str:
        """concepts: [{cid, headline, fitness, gen}], edges: [{parent, child, op}]. Returns HEAD commit hash."""
        with self.lock:
            self.c.checkout()                       # make sure we're on main/HEAD
            self.c.new_change()                     # switches onto the change
            try:
                self.c.query("UNWIND $rows AS r MERGE (c:Concept {cid: r.cid}) "
                             "SET c.headline = r.headline, c.fitness = r.fitness, c.gen = r.gen",
                             {"rows": concepts})
                self.c.query("COMMIT")              # make nodes visible to the MATCH below
                if edges:
                    self.c.query("UNWIND $e AS r MATCH (p:Concept {cid: r.parent}), (k:Concept {cid: r.child}) "
                                 "MERGE (p)-[x:PARENT_OF]->(k) SET x.op = r.op", {"e": edges})
                self.c.query("CHANGE SUBMIT")
            except TuringDBException:
                self.c.query("CHANGE DELETE")
                raise
            finally:
                self.c.checkout()
            h = self.c.query("CALL db.history()")
            return h["commit"].iloc[0].replace("(HEAD)", "")   # newest first

    def concepts_at(self, commit: str | None = None):
        with self.lock:
            self.c.checkout(change="main", commit=commit or "HEAD")
            try:
                df = self.c.query("MATCH (c:Concept) RETURN c.cid AS cid, c.fitness AS fitness, c.gen AS gen ORDER BY cid")
            finally:
                self.c.checkout()
            return df.dropna(subset=["cid"])        # guard: empty-commit null row quirk

    def diff(self, old: str, new: str | None = None) -> dict:
        a = self.concepts_at(old).set_index("cid"); b = self.concepts_at(new).set_index("cid")
        return {"added": sorted(set(b.index) - set(a.index)),
                "removed": sorted(set(a.index) - set(b.index)),
                "changed": [c for c in a.index.intersection(b.index) if a.at[c, "fitness"] != b.at[c, "fitness"]]}

    def ancestors(self, cid: str, depth: int = 10):
        with self.lock:
            return self.c.query(f"MATCH (a:Concept)-[:PARENT_OF*1..{int(depth)}]->(k:Concept {{cid: $cid}}) "
                                "RETURN DISTINCT a.cid AS cid, a.gen AS gen ORDER BY gen", {"cid": cid})
```

**Verified end to end** (embedded, fresh data dir). I ran 2 generations: gen 1 used `MERGE` to update `a` and added `c`, with edges a→c and b→c.

- Results matched expectations:
  - `concepts_at(h1)` returned a and b with the old fitness.
  - HEAD returned a(0.15), b and c.
  - `diff(h1)` returned `{'added': ['c'], 'removed': [], 'changed': ['a']}`.
  - `ancestors("c")` returned a and b.
- Test harness: `/tmp/claude-1000/s/100571603512/scratchpad/tools/tdb/run_adapter.py`.
