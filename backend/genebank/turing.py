"""TuringDB gene bank — the studio's long-term, versioned memory.

Implements backend/genebank/base.py:GeneBank on top of TuringDB 3.1 (embedded by default,
native server optional). Follows docs/research/turingdb.md:

* every write happens inside a change: ``new_change`` -> writes -> ``COMMIT`` -> ``CHANGE SUBMIT``
  -> ``checkout()``;
* ~11 MB on disk per commit, so we write ONE change per generation (all islands together);
  every island of that generation maps to the same commit hash;
* property types are global per graph -> every property name always gets the same Python type
  (no ``None`` values: strings default to "", floats to 0.0, ints to -1);
* there is no diff primitive -> diffs are computed client-side;
* only ONE embedded engine can exist per process (verified: a second ``TuringDB(type="embedded")``
  raises "Could not initialize system event handler"), so clients are shared per data dir and
  several banks (graphs) may share one engine;
* the embedded engine is not known to be thread-safe and the client keeps graph/change/commit
  state on the object -> every DB call is serialised behind one ``threading.Lock`` and the async
  API runs the blocking calls via ``asyncio.to_thread``;
* the root commit can return an all-null row -> all-null rows are dropped.

Nothing here may raise into the evolution engine: every public coroutine catches, logs and
degrades (empty priors, pseudo commit ids, error fields in query results).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from typing import Any, Iterable, Optional

from backend.models import GENE_KEYS, SOURCE_LABELS, Brief, Event, Run

log = logging.getLogger("darwin.genebank.turing")

WIN_FATES = ["survived", "finalist"]
LOSS_FATES = ["killed_predator", "culled", "vetoed"]
DECIDED_FATES = WIN_FATES + LOSS_FATES
MAX_REQUEST_BYTES = 600_000  # TuringDB limit is 1 MiB per request (query + params); stay well below

# --------------------------------------------------------------------------- #
# Shared clients (one embedded engine per process)
# --------------------------------------------------------------------------- #

_CLIENTS: dict[str, tuple[Any, threading.Lock]] = {}
_CLIENTS_LOCK = threading.Lock()


def _shared_client(data_dir: Optional[str], host: Optional[str], port: int) -> tuple[Any, threading.Lock]:
    if host:
        key = f"native:{host}:{port}"
    else:
        key = "embedded:" + os.path.abspath(data_dir or os.path.expanduser("~/.turing"))
    with _CLIENTS_LOCK:
        if key in _CLIENTS:
            return _CLIENTS[key]
        from turingdb import TuringDB  # heavy import, only when actually used

        if host:
            client = TuringDB(host=host, port=port, token=os.getenv("TURINGDB_AUTH_TOKEN") or None)
        else:
            other = [k for k in _CLIENTS if k.startswith("embedded:")]
            if other:
                raise RuntimeError(
                    f"only one embedded TuringDB engine per process; already open: {other[0][9:]}")
            path = key[len("embedded:"):]
            os.makedirs(path, exist_ok=True)
            # The embedded engine installs its own SIGINT/SIGTERM handlers, which swallow Ctrl+C and
            # `kill`. Restore the previous handlers right after it opens, wherever that happens
            # (startup warm-up or lazily inside a request).
            import signal

            saved = {}
            if threading.current_thread() is threading.main_thread():
                saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
            try:
                client = TuringDB(type="embedded", data_dir=path)
            finally:
                for sig, h in saved.items():
                    try:
                        if h is not None:
                            signal.signal(sig, h)
                    except Exception as e:  # pragma: no cover
                        log.warning("could not restore %s handler: %s", sig, e)
        _CLIENTS[key] = (client, threading.Lock())
        return _CLIENTS[key]


def open_embedded_dir() -> Optional[str]:
    """Data dir of the embedded engine already open in this process (only one is possible), if any."""
    with _CLIENTS_LOCK:
        for k in _CLIENTS:
            if k.startswith("embedded:"):
                return k[len("embedded:"):]
    return None


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9']+")
_STOP = set("""a an the and or but for with from into onto your you our ours their them they this that these those
is are was were be been being it its it's of in on at to by as so than then just very more most made make makes
every all any some each here there what when where who why how not no can will would could should have has had
get got one two new now day days like love good great only also about over under after before while""".split())
_WRITE_WORDS = re.compile(
    r"(?<![.\w$])(CREATE|MERGE|SET|DELETE|REMOVE|DROP|CHANGE|COMMIT|DETACH|LOAD|FOREACH|SUBMIT)\b", re.I)
_STRINGS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")


def norm_value(value: Any) -> str:
    return _WS.sub(" ", str(value or "")).strip().lower()


def gene_gid(key: str, value: Any) -> str:
    return f"{key}::{norm_value(value)}"


def keywords(text: str) -> set[str]:
    return {t.strip("'") for t in _TOKEN.findall((text or "").lower())
            if len(t.strip("'")) >= 4 and t.strip("'") not in _STOP}


def _h(text: str, n: int = 12) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:n]


def _s(v: Any) -> str:
    return "" if v is None else str(v)


def _f(v: Any) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _i(v: Any, default: int = -1) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _clean_value(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _clean_value(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean_value(x) for x in v]
    if hasattr(v, "tolist") and not isinstance(v, (str, bytes)):  # numpy arrays / scalars
        try:
            return _clean_value(v.tolist())
        except Exception:  # pragma: no cover
            pass
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:  # pragma: no cover
            pass
    try:
        import pandas as pd

        if v is pd.NA or v is pd.NaT:
            return None
    except Exception:  # pragma: no cover
        pass
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if hasattr(v, "item"):
        try:
            return v.item()
        except Exception:  # pragma: no cover
            pass
    return v


def df_rows(df: Any) -> list[dict[str, Any]]:
    """DataFrame -> list of plain dicts; drops the all-null row quirk of the root commit."""
    if df is None or len(df) == 0:
        return []
    out = []
    for rec in df.to_dict("records"):
        row = {str(k): _clean_value(v) for k, v in rec.items()}
        if all(v is None for v in row.values()):
            continue
        out.append(row)
    return out


def _chunks(rows: list[dict], budget: int = MAX_REQUEST_BYTES) -> Iterable[list[dict]]:
    cur: list[dict] = []
    size = 0
    for r in rows:
        n = len(json.dumps(r, default=str)) + 2
        if cur and size + n > budget:
            yield cur
            cur, size = [], 0
        cur.append(r)
        size += n
    if cur:
        yield cur


def _is_read_only(cypher: str) -> bool:
    return not _WRITE_WORDS.search(_STRINGS.sub("''", cypher or ""))


# --------------------------------------------------------------------------- #
# Named stage queries
# --------------------------------------------------------------------------- #

NAMED_QUERIES: dict[str, dict[str, Any]] = {
    "hooks_japan_not_uk": {
        "title": "Hooks that survived in Japan but died in the UK (every run)",
        "cypher": (
            "MATCH (j:Ad)-[:HAS_GENE]->(g:Gene)<-[:HAS_GENE]-(u:Ad) "
            "WHERE g.key = 'hook' AND j.island = 'Japan' AND j.fate IN ['survived', 'finalist'] "
            "AND u.island = 'UK' AND u.fate IN ['killed_predator', 'culled', 'vetoed'] "
            "RETURN g.value AS hook, count(DISTINCT j) AS japan_survivors, count(DISTINCT u) AS uk_deaths, "
            "collect(DISTINCT u.fate) AS uk_fates, count(DISTINCT j.run_id) AS runs "
            "ORDER BY japan_survivors DESC, uk_deaths DESC LIMIT 25"
        ),
    },
    "top_genes_by_island": {
        "title": "Top gene values per island by win rate (every run)",
        "cypher": (
            "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) "
            "WHERE a.fate IN ['survived', 'finalist', 'killed_predator', 'culled', 'vetoed'] "
            "WITH a.island AS island, g.key AS key, g.value AS value, count(a) AS n, "
            "sum(CASE WHEN a.fate IN ['survived', 'finalist'] THEN 1 ELSE 0 END) AS wins "
            "WHERE n >= 2 "
            "RETURN island, key, value, wins, n, 1.0 * wins / n AS win_rate "
            "ORDER BY win_rate DESC, n DESC LIMIT 40"
        ),
    },
    "deadliest_claims": {
        "title": "Claims most often killed by the predators",
        "cypher": (
            "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) "
            "WHERE g.key = 'claim' AND a.fate = 'killed_predator' "
            "OPTIONAL MATCH (a)-[:KILLED_BY]->(r:Reaction) "
            "RETURN g.value AS claim, count(DISTINCT a) AS kills, "
            "collect(DISTINCT r.judge_kind) AS predators, collect(DISTINCT r.quote) AS reasons, "
            "collect(DISTINCT a.island) AS islands "
            "ORDER BY kills DESC LIMIT 20"
        ),
    },
    "lineage_of_winner": {
        "title": "Family tree of the fittest finalist / survivor",
        "cypher": (
            "MATCH (w:Ad) WHERE w.fate IN ['finalist', 'survived'] "
            "WITH w ORDER BY w.winner DESC, w.fitness DESC LIMIT 1 "
            "MATCH (anc:Ad)-[:PARENT_OF*1..12]->(w) "
            "RETURN DISTINCT w.id AS winner, w.headline AS winner_headline, anc.id AS ancestor, "
            "anc.generation AS generation, anc.island AS island, anc.origin AS origin, "
            "anc.fate AS fate, anc.fitness AS fitness, anc.headline AS headline "
            "ORDER BY generation DESC"
        ),
    },
    "graveyard": {
        "title": "Every dead ad and what killed it",
        "cypher": (
            "MATCH (a:Ad) WHERE a.fate IN ['killed_predator', 'culled', 'vetoed'] "
            "RETURN a.run_id AS run_id, a.generation AS generation, a.island AS island, a.id AS ad, "
            "a.fate AS fate, a.cause AS cause, a.headline AS headline "
            "ORDER BY generation DESC LIMIT 100"
        ),
    },
    "family_tree": {
        "title": "Parent -> child edges (paste into the visualizer)",
        "cypher": (
            "MATCH (p:Ad)-[e:PARENT_OF]->(c:Ad) "
            "RETURN p.id AS parent, c.id AS child, e.origin AS origin, c.generation AS generation, "
            "c.island AS island, c.fate AS fate ORDER BY generation LIMIT 500"
        ),
    },
}


# --------------------------------------------------------------------------- #
# Per-run in-memory buffer
# --------------------------------------------------------------------------- #


class _RunState:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.meta: dict[str, Any] = {}
        self.ads: dict[str, dict[str, Any]] = {}
        self.reactions: dict[str, dict[str, Any]] = {}
        self.finalists: set[str] = set()
        self.winner: str = ""
        self.decided_gen: int = -1
        self.finished = False
        # what has already been written (for change detection)
        self.written_ads: dict[str, tuple] = {}
        self.written_structure: set[str] = set()  # ad ids whose genes/parents/gen edges exist
        self.written_reactions: dict[str, tuple] = {}
        self.written_meta: Optional[tuple] = None

    # ---- events ---------------------------------------------------------- #
    def apply(self, ev: Event) -> bool:
        """Mirror one event into memory. Returns True if the caller should flush now."""
        d = ev.data or {}
        t = ev.type
        if t == "run_started":
            run = d.get("run") or {}
            brief = run.get("brief") or {}
            self.meta.update({
                "product": brief.get("product", ""), "brand": brief.get("brand", ""),
                "audience_notes": brief.get("audience_notes", ""),
                "brand_rules": "; ".join(brief.get("brand_rules") or []),
                "islands": list(brief.get("islands") or []),
                "parent_run_id": run.get("parent_run_id") or self.meta.get("parent_run_id", ""),
                "forked_from_generation": _i(run.get("forked_from_generation"),
                                             self.meta.get("forked_from_generation", -1)),
                "created_at": _f(run.get("created_at") or ev.ts),
            })
        elif t == "run_forked":
            self.meta["parent_run_id"] = _s(d.get("parent_run_id"))
            self.meta["forked_from_generation"] = _i(d.get("from_generation"))
        elif t == "ad_born":
            ad = d.get("ad") or {}
            if ad.get("id"):
                cur = self.ads.get(ad["id"], {})
                cur.update(ad)
                self.ads[ad["id"]] = cur
        elif t == "ad_killed":
            ad = self.ads.get(d.get("ad_id", ""))
            if ad is not None:
                ad["status"] = "dead"
                ad["killed_by"] = d.get("killed_by") or ad.get("killed_by")
                ad["cause_of_death"] = d.get("cause_of_death") or ad.get("cause_of_death")
        elif t == "ad_culled":
            ad = self.ads.get(d.get("ad_id", ""))
            if ad is not None:
                ad["status"] = "dead"
                ad["killed_by"] = "selection"
                ad["cause_of_death"] = d.get("cause_of_death") or ad.get("cause_of_death")
        elif t == "predator_verdict":
            ad_id, pred = d.get("ad_id", ""), d.get("predator", "")
            if ad_id and pred:
                ad = self.ads.get(ad_id, {})
                kill = d.get("verdict") == "kill"
                self.reactions[f"{ad_id}:{pred}"] = {
                    "rid": f"{ad_id}:{pred}", "ad_id": ad_id, "judge": SOURCE_LABELS.get(pred, pred),
                    "judge_kind": pred, "score": 0.0 if kill else 1.0, "quote": _s(d.get("reason")),
                    "persona": "", "provenance": "predator verdict", "simulated": True,
                    "island": _s(ad.get("island")), "verdict": "kill" if kill else "pass",
                }
        elif t == "ad_scored":
            ad_id = d.get("ad_id", "")
            ad = self.ads.get(ad_id)
            if ad is not None:
                fit = dict(ad.get("fitness") or {})
                fit.update({k: _f(v) for k, v in (d.get("fitness") or {}).items()})
                ad["fitness"] = fit
            r = d.get("reaction")
            if ad_id and r:
                self._add_reaction(ad_id, r, f"{ad_id}:{r.get('judge_kind', 'judge')}")
        elif t == "finals_imported":
            for r in d.get("reactions") or []:
                ad_id = r.get("ad_id", "")
                if ad_id:
                    rid = f"{ad_id}:{r.get('judge_kind', 'brox')}:{_h(_s(r.get('persona')) + _s(r.get('quote')), 8)}"
                    self._add_reaction(ad_id, r, rid)
        elif t == "human_veto":
            ids = d.get("lineage_ad_ids")
            for aid in (ids if isinstance(ids, list) else [d.get("ad_id")]):
                ad = self.ads.get(aid or "")
                if ad is not None:
                    ad["status"] = "vetoed"
                    ad["killed_by"] = "human_veto"
                    ad["cause_of_death"] = ad.get("cause_of_death") or ("vetoed: " + _s(d.get("reason")))
        elif t == "human_rescue":
            ad = self.ads.get(d.get("ad_id", ""))
            if ad is not None:
                ad["status"] = "rescued"
                ad["killed_by"] = None
        elif t == "selection_done":
            gen = _i(d.get("generation"))
            for aid in list(d.get("elites") or []) + list(d.get("parents") or []):
                ad = self.ads.get(aid)
                if ad is not None:
                    ad["_selected_gen"] = gen
        elif t == "generation_committed":
            self.decided_gen = max(self.decided_gen, _i(d.get("generation")))
        elif t == "finals_started":
            fin = d.get("finals") or {}
            self.finalists.update(fin.get("finalist_ids") or [])
            self.decided_gen = max(self.decided_gen, max((_i(a.get("generation")) for a in self.ads.values()),
                                                         default=-1))
        elif t == "run_finished":
            self.winner = _s(d.get("winner_id"))
            self.finished = True
            self.decided_gen = max(self.decided_gen, max((_i(a.get("generation")) for a in self.ads.values()),
                                                         default=-1))
            return True
        return False

    def _add_reaction(self, ad_id: str, r: dict, rid: str) -> None:
        kind = _s(r.get("judge_kind"))
        self.reactions[rid] = {
            "rid": rid, "ad_id": ad_id, "judge": _s(r.get("judge") or SOURCE_LABELS.get(kind, kind)),
            "judge_kind": kind, "score": _f(r.get("score")), "quote": _s(r.get("quote")),
            "persona": _s(r.get("persona")), "provenance": _s(r.get("provenance")),
            "simulated": bool(r.get("simulated", True)), "island": _s(r.get("island")),
            "verdict": "",
        }

    def apply_run(self, run: Run) -> None:
        b = run.brief
        self.meta.update({
            "product": b.product, "brand": b.brand, "audience_notes": b.audience_notes,
            "brand_rules": "; ".join(b.brand_rules), "islands": list(b.islands),
            "parent_run_id": run.parent_run_id or "",
            "forked_from_generation": _i(run.forked_from_generation),
            "created_at": _f(run.created_at),
        })
        # A fork's events start with copies of the parent's ads (same ids, generations <= fork point).
        # Those Ad nodes belong to the parent run: writing them here would re-home them (MERGE on id) and
        # overwrite the parent's fates. The fork links to them through PARENT_OF edges instead.
        fork_gen = run.forked_from_generation if run.parent_run_id else None
        for ad in run.ads.values():
            if fork_gen is not None and ad.generation <= int(fork_gen):
                continue
            cur = self.ads.get(ad.id, {})
            cur.update(ad.model_dump(mode="json"))
            self.ads[ad.id] = cur
        self.finalists.update(run.finals.finalist_ids)

    # ---- derived ----------------------------------------------------------- #
    def fate(self, ad: dict) -> str:
        status = _s(ad.get("status")) or "alive"
        kb = _s(ad.get("killed_by"))
        if status == "vetoed" or kb == "human_veto":
            return "vetoed"
        if status == "dead":
            return "killed_predator" if kb.startswith("predator") else "culled"
        if ad.get("id") in self.finalists or (self.winner and ad.get("id") == self.winner):
            return "finalist"
        if _i(ad.get("generation"), 0) > self.decided_gen and "_selected_gen" not in ad and not self.finished:
            return "pending"
        return "survived"

    @staticmethod
    def primary_fitness(ad: dict) -> float:
        fit = ad.get("fitness") or {}
        for k in ("mirofish", "local_crowd"):
            if k in fit:
                return _f(fit[k])
        return 0.0


# --------------------------------------------------------------------------- #
# The bank
# --------------------------------------------------------------------------- #


class TuringGeneBank:
    name = "turingdb"

    def __init__(self, data_dir: str, graph: str = "darwin", host: Optional[str] = None, port: int = 6666,
                 strict: bool = False):
        # strict=False (default): never raise, log + degrade. strict=True: re-raise so a wrapper
        # (genebank/__init__.py ResilientGeneBank) can fall back to the JSON bank.
        self.strict = strict
        self.data_dir = os.path.abspath(data_dir) if data_dir else None
        self.graph = graph
        self.host = host
        self._client, self._db_lock = _shared_client(self.data_dir, host, port)  # may raise -> factory falls back
        self._state_lock = threading.Lock()
        self._runs: dict[str, _RunState] = {}
        self._commits: dict[str, dict[str, str]] = {}  # run_id -> {str(gen): hash}
        self._pending_commit_props: list[dict[str, str]] = []
        self._docs: Optional[list[dict[str, Any]]] = None  # cached seed docs (sid, label, kw)
        self._sidecar = (os.path.join(self.data_dir, f"darwin_commits_{graph}.json")
                         if self.data_dir and not host else None)
        self._load_sidecar()
        with self._db_lock:
            c = self._client
            if graph in c.list_available_graphs():
                c.load_graph(graph, raise_if_loaded=False)  # BEFORE set_graph (restart quirk)
            else:
                c.create_graph(graph)
            c.set_graph(graph)
            c.checkout()

    # ------------------------------------------------------------------ infra
    def _load_sidecar(self) -> None:
        if self._sidecar and os.path.exists(self._sidecar):
            try:
                with open(self._sidecar, encoding="utf-8") as fh:
                    self._commits = json.load(fh)
            except Exception as e:  # pragma: no cover
                log.warning("genebank: could not read commit sidecar: %s", e)

    def _save_sidecar(self) -> None:
        if not self._sidecar:
            return
        try:
            tmp = self._sidecar + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._commits, fh, indent=1)
            os.replace(tmp, self._sidecar)
        except Exception as e:  # pragma: no cover
            log.warning("genebank: could not write commit sidecar: %s", e)

    def _st(self, run_id: str) -> _RunState:
        st = self._runs.get(run_id)
        if st is None:
            st = self._runs[run_id] = _RunState(run_id)
        return st

    def _main(self) -> Any:
        """Must hold _db_lock. Point the shared client at our graph's main/HEAD."""
        c = self._client
        if c.get_graph() != self.graph:
            c.set_graph(self.graph)
        c.checkout()
        return c

    def _head(self) -> str:
        df = self._client.query("CALL db.history()")
        if len(df) == 0:
            return ""
        return str(df["commit"].iloc[0]).replace("(HEAD)", "").strip()

    def _read(self, cypher: str, params: Optional[dict] = None, commit: Optional[str] = None
              ) -> tuple[list[dict[str, Any]], float]:
        with self._db_lock:
            c = self._main()
            if commit:
                c.checkout(change="main", commit=commit)
            try:
                t0 = time.perf_counter()
                df = c.query(cypher, params or None)
                ms = (time.perf_counter() - t0) * 1000.0
            finally:
                if commit:
                    c.checkout()
        return df_rows(df), round(ms, 2)

    @staticmethod
    def _bulk(c: Any, cypher: str, rows: list[dict]) -> None:
        for chunk in _chunks(rows):
            c.query(cypher, {"rows": chunk})

    # ------------------------------------------------------------- payloads
    def _payload(self, st: _RunState) -> dict[str, list[dict]]:
        """Must hold _state_lock. Everything not yet written for this run."""
        p: dict[str, list[dict]] = {k: [] for k in (
            "run", "brief", "brand", "island", "generation", "ad", "gene", "reaction", "quote",
            "has_gene", "parent_of", "in_generation", "on_island", "survived_in", "evaluated_by",
            "killed_by", "cites", "in_run", "for_brief", "of_brand", "forked_from", "similar")}
        rid = st.run_id
        m = st.meta
        meta_sig = (m.get("product"), m.get("brand"), m.get("audience_notes"), m.get("parent_run_id"),
                    m.get("forked_from_generation"), tuple(m.get("islands") or []))
        new_meta = meta_sig != st.written_meta
        if new_meta:
            brief_id = f"{rid}:brief"
            p["run"].append({"id": rid, "product": _s(m.get("product")), "brand": _s(m.get("brand")),
                             "parent_run_id": _s(m.get("parent_run_id")),
                             "forked_from_generation": _i(m.get("forked_from_generation")),
                             "created_at": _f(m.get("created_at") or time.time())})
            p["brief"].append({"id": brief_id, "product": _s(m.get("product")), "brand": _s(m.get("brand")),
                               "audience_notes": _s(m.get("audience_notes")),
                               "brand_rules": _s(m.get("brand_rules"))})
            p["for_brief"].append({"a": rid, "b": brief_id})
            if m.get("brand"):
                p["brand"].append({"name": _s(m["brand"])})
                p["of_brand"].append({"a": brief_id, "b": _s(m["brand"])})
            if m.get("parent_run_id"):
                p["forked_from"].append({"a": rid, "b": _s(m["parent_run_id"])})
            for isl in m.get("islands") or []:
                p["island"].append({"name": isl})
        gens: set[int] = set()
        islands: set[str] = set()
        genes: dict[str, dict] = {}
        for ad in st.ads.values():
            aid = ad.get("id")
            if not aid:
                continue
            fate = st.fate(ad)
            gen = _i(ad.get("generation"), 0)
            row = {
                "id": aid, "run_id": rid, "generation": gen, "island": _s(ad.get("island")),
                "origin": _s(ad.get("origin")), "headline": _s(ad.get("headline")),
                "script": _s(ad.get("script")), "species_name": _s(ad.get("species_name")),
                "status": _s(ad.get("status")) or "alive", "fate": fate,
                "fitness": st.primary_fitness(ad), "cause": _s(ad.get("cause_of_death")),
                "killed_by": _s(ad.get("killed_by")), "rescued": _s(ad.get("status")) == "rescued",
                "winner": bool(st.winner and aid == st.winner), "created_at": _f(ad.get("created_at")),
            }
            sig = tuple(sorted(row.items()))
            if st.written_ads.get(aid) == sig:
                continue
            p["ad"].append(row)
            gid = f"{rid}:{gen}"
            if aid not in st.written_structure:
                gens.add(gen)
                islands.add(row["island"])
                p["in_generation"].append({"a": aid, "b": gid})
                p["on_island"].append({"a": aid, "b": row["island"]})
                mutated = set(ad.get("mutated_genes") or [])
                for key, value in (ad.get("genome") or {}).items():
                    if key not in GENE_KEYS or not _s(value).strip():
                        continue
                    g = gene_gid(key, value)
                    genes[g] = {"gid": g, "key": key, "value": _s(value).strip()}
                    p["has_gene"].append({"a": aid, "b": g, "mutated": key in mutated})
                for par in ad.get("parents") or []:
                    p["parent_of"].append({"a": par, "b": aid, "origin": row["origin"]})
            if fate in WIN_FATES:
                p["survived_in"].append({"a": aid, "b": gid})
            if fate == "killed_predator":
                kb = row["killed_by"]
                r_id = f"{aid}:{kb}"
                if r_id not in st.reactions:
                    st.reactions[r_id] = {
                        "rid": r_id, "ad_id": aid, "judge": SOURCE_LABELS.get(kb, kb), "judge_kind": kb,
                        "score": 0.0, "quote": row["cause"], "persona": "", "provenance": "ad_killed",
                        "simulated": True, "island": row["island"], "verdict": "kill"}
                p["killed_by"].append({"a": aid, "b": r_id})
        for g in sorted(gens):
            p["generation"].append({"gid": f"{rid}:{g}", "run_id": rid, "generation": g})
            p["in_run"].append({"a": f"{rid}:{g}", "b": rid})
        for isl in islands:
            if isl:
                p["island"].append({"name": isl})
        p["gene"] = list(genes.values())
        for r in st.reactions.values():
            sig = tuple(sorted(r.items()))
            if st.written_reactions.get(r["rid"]) == sig:
                continue
            p["reaction"].append(dict(r))
            p["evaluated_by"].append({"a": r["ad_id"], "b": r["rid"]})
            if r["quote"] and not r["judge_kind"].startswith("predator"):
                qid = _h(r["quote"])
                p["quote"].append({"qid": qid, "text": r["quote"], "persona": r["persona"],
                                   "simulated": r["simulated"]})
                p["cites"].append({"a": r["rid"], "b": qid})
        # link new genes to cached seed docs
        if genes and self._docs:
            for g in genes.values():
                p["similar"].extend(self._similar_edges(g, self._docs))
        p["island"] = list({r["name"]: r for r in p["island"]}.values())
        return p

    @staticmethod
    def _similar_edges(gene: dict, docs: list[dict], max_score: float = 0.0) -> list[dict]:
        gk = keywords(gene["value"])
        out = []
        if not gk:
            return out
        for d in docs:
            shared = gk & d["kw"]
            if shared:
                out.append({"a": d["sid"], "label": d["label"], "b": gene["gid"],
                            "score": round(len(shared) / len(gk), 3), "shared": ",".join(sorted(shared))})
        return out

    @staticmethod
    def _has_data(p: dict[str, list]) -> bool:
        return any(p[k] for k in p)

    def _mark_written(self, st: _RunState, p: dict[str, list]) -> None:
        if p["run"]:
            m = st.meta
            st.written_meta = (m.get("product"), m.get("brand"), m.get("audience_notes"), m.get("parent_run_id"),
                               m.get("forked_from_generation"), tuple(m.get("islands") or []))
        for row in p["ad"]:
            st.written_ads[row["id"]] = tuple(sorted(row.items()))
            st.written_structure.add(row["id"])
        for r in p["reaction"]:
            st.written_reactions[r["rid"]] = tuple(sorted(r.items()))

    def _write(self, p: dict[str, list]) -> str:
        """Must hold _db_lock. One change: nodes, COMMIT, edges, CHANGE SUBMIT. Returns HEAD hash."""
        c = self._main()
        c.new_change()  # switches the client onto the change
        try:
            B = self._bulk
            B(c, "UNWIND $rows AS r MERGE (n:Run {id: r.id}) SET n.product = r.product, n.brand = r.brand, "
                 "n.parent_run_id = r.parent_run_id, n.forked_from_generation = r.forked_from_generation, "
                 "n.created_at = r.created_at", p["run"])
            B(c, "UNWIND $rows AS r MERGE (n:Brief {id: r.id}) SET n.product = r.product, n.brand = r.brand, "
                 "n.audience_notes = r.audience_notes, n.brand_rules = r.brand_rules", p["brief"])
            B(c, "UNWIND $rows AS r MERGE (n:Brand {name: r.name})", p["brand"])
            B(c, "UNWIND $rows AS r MERGE (n:Island {name: r.name})", p["island"])
            B(c, "UNWIND $rows AS r MERGE (n:Generation {gid: r.gid}) SET n.run_id = r.run_id, "
                 "n.generation = r.generation", p["generation"])
            B(c, "UNWIND $rows AS r MERGE (n:Ad {id: r.id}) SET n.run_id = r.run_id, n.generation = r.generation, "
                 "n.island = r.island, n.origin = r.origin, n.headline = r.headline, n.script = r.script, "
                 "n.species_name = r.species_name, n.status = r.status, n.fate = r.fate, n.fitness = r.fitness, "
                 "n.cause = r.cause, n.killed_by = r.killed_by, n.rescued = r.rescued, n.winner = r.winner, "
                 "n.created_at = r.created_at", p["ad"])
            B(c, "UNWIND $rows AS r MERGE (n:Gene {gid: r.gid}) ON CREATE SET n.key = r.key, n.value = r.value",
              p["gene"])
            B(c, "UNWIND $rows AS r MERGE (n:Reaction {rid: r.rid}) SET n.ad_id = r.ad_id, n.judge = r.judge, "
                 "n.judge_kind = r.judge_kind, n.score = r.score, n.quote = r.quote, n.persona = r.persona, "
                 "n.provenance = r.provenance, n.simulated = r.simulated, n.island = r.island, "
                 "n.verdict = r.verdict", p["reaction"])
            B(c, "UNWIND $rows AS r MERGE (n:Quote {qid: r.qid}) SET n.text = r.text, n.persona = r.persona, "
                 "n.simulated = r.simulated", p["quote"])
            if self._pending_commit_props:
                B(c, "UNWIND $rows AS r MATCH (n:Generation {gid: r.gid}) SET n.commit = r.commit",
                  self._pending_commit_props)
            c.query("COMMIT")  # make the nodes visible to the edge MATCHes below
            E = [
                ("has_gene", "Ad", "id", "Gene", "gid", "HAS_GENE", "SET e.mutated = r.mutated"),
                ("parent_of", "Ad", "id", "Ad", "id", "PARENT_OF", "SET e.origin = r.origin"),
                ("in_generation", "Ad", "id", "Generation", "gid", "IN_GENERATION", ""),
                ("on_island", "Ad", "id", "Island", "name", "ON_ISLAND", ""),
                ("survived_in", "Ad", "id", "Generation", "gid", "SURVIVED_IN", ""),
                ("evaluated_by", "Ad", "id", "Reaction", "rid", "EVALUATED_BY", ""),
                ("killed_by", "Ad", "id", "Reaction", "rid", "KILLED_BY", ""),
                ("cites", "Reaction", "rid", "Quote", "qid", "CITES", ""),
                ("in_run", "Generation", "gid", "Run", "id", "IN_RUN", ""),
                ("for_brief", "Run", "id", "Brief", "id", "FOR_BRIEF", ""),
                ("of_brand", "Brief", "id", "Brand", "name", "OF_BRAND", ""),
                ("forked_from", "Run", "id", "Run", "id", "FORKED_FROM", ""),
            ]
            for key, la, pa, lb, pb, et, extra in E:
                if p.get(key):
                    B(c, f"UNWIND $rows AS r MATCH (x:{la} {{{pa}: r.a}}), (y:{lb} {{{pb}: r.b}}) "
                         f"MERGE (x)-[e:{et}]->(y) {extra}", p[key])
            for label in ("CompetitorAd", "Review"):
                rows = [r for r in p.get("similar", []) if r["label"] == label]
                if rows:
                    B(c, f"UNWIND $rows AS r MATCH (x:{label} {{sid: r.a}}), (y:Gene {{gid: r.b}}) "
                         "MERGE (x)-[e:SIMILAR_TO]->(y) SET e.score = r.score, e.shared = r.shared", rows)
            c.query("CHANGE SUBMIT")
        except Exception:
            try:
                c.query("CHANGE DELETE")
            except Exception:
                pass
            raise
        finally:
            c.checkout()
        self._pending_commit_props = []
        return self._head()

    def _flush_sync(self, run_id: str, generations: Iterable[int] = ()) -> str:
        with self._state_lock:
            st = self._st(run_id)
            p = self._payload(st)
        gens = [int(g) for g in generations]
        known = self._commits.get(run_id, {})
        if not self._has_data(p):
            for g in gens:
                if str(g) in known:
                    return known[str(g)]
            with self._db_lock:
                self._main()
                h = self._head()
            if gens and h:
                with self._state_lock:
                    runc = self._commits.setdefault(run_id, {})
                    for g in gens:
                        runc[str(g)] = h
                    self._save_sidecar()
            return h
        with self._db_lock:
            h = self._write(p)
        with self._state_lock:
            self._mark_written(st, p)
            runc = self._commits.setdefault(run_id, {})
            for g in gens:
                runc[str(g)] = h
                self._pending_commit_props.append({"gid": f"{run_id}:{g}", "commit": h})
            self._save_sidecar()
        return h

    # ================================================================ API
    async def record_event(self, ev: Event) -> None:
        try:
            if isinstance(ev, dict):
                ev = Event.model_validate(ev)
            with self._state_lock:
                flush = self._st(ev.run_id).apply(ev)
            if flush:
                await asyncio.to_thread(self._flush_sync, ev.run_id, ())
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): record_event %s failed: %s", getattr(ev, "type", "?"), e)

    async def commit_generation(self, run: Run, generation: int, island: str) -> str:
        """One change per generation for ALL islands. The first call of a generation writes the
        change; later calls for other islands return the same hash unless new data arrived."""
        try:
            return await asyncio.to_thread(self._commit_sync, run, generation)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): commit_generation failed, degrading: %s", e)
            return f"local:{run.id}:{generation}:{island}"

    def _commit_sync(self, run: Run, generation: int) -> str:
        with self._state_lock:
            st = self._st(run.id)
            st.apply_run(run)
            st.decided_gen = max(st.decided_gen, generation)
        return self._flush_sync(run.id, [generation])

    async def flush(self, run_id: str) -> Optional[str]:
        try:
            return await asyncio.to_thread(self._flush_sync, run_id, ())
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): flush failed: %s", e)
            return None

    def ingest_events(self, events: Iterable[Any]) -> dict[str, str]:
        """Synchronous bulk ingest (backfill): one change per run. Returns {run_id: commit}."""
        runs: dict[str, set[int]] = {}
        with self._state_lock:
            for ev in events:
                ev = ev if isinstance(ev, Event) else Event.model_validate(ev)
                st = self._st(ev.run_id)
                st.apply(ev)
                gens = runs.setdefault(ev.run_id, set())
                if ev.type == "generation_committed":
                    gens.add(_i(ev.data.get("generation"), 0))
        out = {}
        for run_id, gens in runs.items():
            existing = self._commits.get(run_id, {})
            out[run_id] = self._flush_sync(run_id, [g for g in gens if str(g) not in existing])
        return out

    # -------------------------------------------------------------- priors
    PRIORS_CYPHER = (
        "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.island = $island AND a.fate IN $decided{aud} "
        "RETURN g.key AS key, g.value AS value, count(a) AS n, "
        "sum(CASE WHEN a.fate IN $wins THEN 1 ELSE 0 END) AS wins"
    )
    AUD_FILTER = (" AND EXISTS {{ MATCH (a)-[:HAS_GENE]->(al:Gene) WHERE al.key = 'audience_lens' "
                  "AND toLower(al.value) CONTAINS $aud }}")

    async def priors(self, island: str, audience: Optional[str] = None, limit: int = 8) -> dict[str, list[dict]]:
        try:
            return await asyncio.to_thread(self._priors_sync, island, audience, limit)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): priors failed: %s", e)
            return {}

    def _priors_sync(self, island: str, audience: Optional[str], limit: int) -> dict[str, list[dict]]:
        params = {"island": island, "decided": DECIDED_FATES, "wins": WIN_FATES}
        rows: list[dict] = []
        if audience and audience.strip():
            cy = self.PRIORS_CYPHER.format(aud=self.AUD_FILTER.format())
            rows, _ = self._read(cy, {**params, "aud": norm_value(audience)})
        if not rows:
            rows, _ = self._read(self.PRIORS_CYPHER.format(aud=""), params)
        out: dict[str, list[dict]] = {}
        for r in rows:
            n = _i(r.get("n"), 0)
            if not r.get("key") or n <= 0:
                continue
            wins = _f(r.get("wins"))
            out.setdefault(r["key"], []).append(
                {"value": r.get("value") or "", "win_rate": round(wins / n, 4), "n": n})
        for k in out:
            out[k].sort(key=lambda x: (-x["win_rate"], -x["n"], x["value"]))
            out[k] = out[k][: max(1, int(limit))]
        return out

    # ---------------------------------------------------------------- fork
    async def fork(self, run_id: str, generation: int, new_run_id: str) -> Optional[str]:
        try:
            h = await asyncio.to_thread(self.commit_for, run_id, generation)
            if not h:
                return None
            with self._state_lock:
                st = self._st(new_run_id)
                st.meta.setdefault("parent_run_id", run_id)
                st.meta.setdefault("forked_from_generation", int(generation))
            return f"fork:{new_run_id}@{h}"
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): fork failed: %s", e)
            return None

    def commit_for(self, run_id: str, generation: int) -> Optional[str]:
        h = self._commits.get(run_id, {}).get(str(int(generation)))
        if h:
            return h
        rows, _ = self._read("MATCH (g:Generation {gid: $gid}) RETURN g.commit AS commit",
                             {"gid": f"{run_id}:{int(generation)}"})
        for r in rows:
            if r.get("commit"):
                return r["commit"]
        return None

    def ads_at(self, commit: Optional[str] = None, run_id: Optional[str] = None) -> list[dict[str, Any]]:
        """Time travel: Ad rows as they were at `commit` (None = HEAD)."""
        cy = ("MATCH (a:Ad) {where}RETURN a.id AS id, a.run_id AS run_id, a.generation AS generation, "
              "a.island AS island, a.fate AS fate, a.fitness AS fitness ORDER BY id")
        where = "WHERE a.run_id = $run " if run_id else ""
        rows, _ = self._read(cy.format(where=where), {"run": run_id} if run_id else None, commit=commit)
        return [r for r in rows if r.get("id")]

    def diff_commits(self, old: str, new: Optional[str] = None, run_id: Optional[str] = None) -> dict[str, Any]:
        """Client-side diff (TuringDB has no diff primitive): same query at two commits."""
        a = {r["id"]: r for r in self.ads_at(old, run_id)}
        b = {r["id"]: r for r in self.ads_at(new, run_id)}
        return {
            "added": sorted(set(b) - set(a)),
            "removed": sorted(set(a) - set(b)),
            "fate_changed": sorted(k for k in set(a) & set(b) if a[k].get("fate") != b[k].get("fate")),
        }

    # ---------------------------------------------------------------- diff
    DIFF_CYPHER = (
        "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.run_id = $run AND a.generation = $gen "
        "AND a.island IN $islands{alive} "
        "RETURN a.island AS island, g.key AS key, g.value AS value, count(a) AS n ORDER BY n DESC"
    )

    async def diff_islands(self, run_id: str, a: str, b: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._diff_sync, run_id, a, b)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): diff_islands failed: %s", e)
            return {"a": a, "b": b, "genes": {}, "cypher": "", "error": str(e), "backend": self.name}

    def _diff_sync(self, run_id: str, a: str, b: str) -> dict[str, Any]:
        rows, ms0 = self._read("MATCH (a:Ad) WHERE a.run_id = $run RETURN max(a.generation) AS gen", {"run": run_id})
        gen = _i(rows[0].get("gen")) if rows else -1
        alive = " AND NOT a.fate IN ['killed_predator', 'vetoed']"
        cypher = self.DIFF_CYPHER.format(alive=alive)
        params = {"run": run_id, "gen": gen, "islands": [a, b]}
        rows, ms = self._read(cypher, params)
        if {r.get("island") for r in rows} != {a, b}:  # an island was wiped out: use the whole population
            cypher = self.DIFF_CYPHER.format(alive="")
            rows, ms = self._read(cypher, params)
        per: dict[str, dict[str, list[tuple[str, int]]]] = {a: {}, b: {}}
        for r in rows:
            isl, key = r.get("island"), r.get("key")
            if isl in per and key:
                per[isl].setdefault(key, []).append((r.get("value") or "", _i(r.get("n"), 0)))
        genes: dict[str, Any] = {}
        for key in GENE_KEYS:
            av = sorted(per[a].get(key, []), key=lambda x: (-x[1], x[0]))
            bv = sorted(per[b].get(key, []), key=lambda x: (-x[1], x[0]))
            if not av and not bv:
                continue
            a_best = {norm_value(v) for v, n in av if av and n == av[0][1]}
            b_best = {norm_value(v) for v, n in bv if bv and n == bv[0][1]}
            genes[key] = {
                "a_top": [v for v, _ in av[:3]], "b_top": [v for v, _ in bv[:3]],
                "a_counts": [n for _, n in av[:3]], "b_counts": [n for _, n in bv[:3]],
                "split": bool(a_best and b_best and not (a_best & b_best)),
            }
        return {"a": a, "b": b, "run_id": run_id, "generation": gen, "genes": genes,
                "cypher": cypher, "params": params, "ms": round(ms0 + ms, 2), "backend": self.name}

    # --------------------------------------------------------------- query
    async def query(self, name: str, cypher: Optional[str] = None) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._query_sync, name, cypher)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): query %s failed: %s", name, e)
            q = NAMED_QUERIES.get(name, {}).get("cypher") or cypher or ""
            return {"name": name, "cypher": q, "rows": [], "ms": 0.0, "backend": self.name, "error": str(e)}

    def _query_sync(self, name: str, cypher: Optional[str]) -> dict[str, Any]:
        if name in NAMED_QUERIES:
            q = NAMED_QUERIES[name]
            rows, ms = self._read(q["cypher"])
            return {"name": name, "title": q["title"], "cypher": q["cypher"], "rows": rows, "ms": ms,
                    "backend": self.name}
        if not cypher:
            return {"name": name, "cypher": "", "rows": [], "ms": 0.0, "backend": self.name,
                    "error": f"unknown query '{name}' (known: {', '.join(NAMED_QUERIES)}) and no cypher given"}
        if not _is_read_only(cypher):
            return {"name": name, "cypher": cypher, "rows": [], "ms": 0.0, "backend": self.name,
                    "error": "custom queries are read-only (no CREATE/MERGE/SET/DELETE/CHANGE/COMMIT)"}
        rows, ms = self._read(cypher)
        return {"name": name, "cypher": cypher, "rows": rows[:1000], "ms": ms, "backend": self.name}

    # ----------------------------------------------------------- seed docs
    def _load_docs(self) -> list[dict[str, Any]]:
        if self._docs is None:
            docs = []
            for label in ("CompetitorAd", "Review"):
                rows, _ = self._read(f"MATCH (d:{label}) RETURN d.sid AS sid, d.text AS text")
                docs += [{"sid": r["sid"], "label": label, "kw": keywords(r.get("text") or "")}
                         for r in rows if r.get("sid")]
            self._docs = docs
        return self._docs

    async def add_seed_docs(self, docs: list[dict[str, Any]]) -> int:
        try:
            return await asyncio.to_thread(self._add_docs_sync, docs)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): add_seed_docs failed: %s", e)
            return 0

    def _add_docs_sync(self, docs: list[dict[str, Any]]) -> int:
        self._load_docs()
        rows: dict[str, dict] = {}
        for d in docs or []:
            text = _s(d.get("text") or d.get("content") or d.get("headline")).strip()
            if not text:
                continue
            kind = _s(d.get("kind") or d.get("type") or "competitor_ad")
            label = "Review" if kind == "review" else "CompetitorAd"
            sid = f"{'rv' if label == 'Review' else 'ca'}:{_h(text)}"
            rows[sid] = {"sid": sid, "label": label, "text": text, "island": _s(d.get("island")),
                         "sentiment": _s(d.get("sentiment")), "source_url": _s(d.get("source_url")),
                         "source": _s(d.get("source"))}
        if not rows:
            return 0
        genes, _ = self._read("MATCH (g:Gene) RETURN g.gid AS gid, g.key AS key, g.value AS value")
        new_docs = [{"sid": r["sid"], "label": r["label"], "kw": keywords(r["text"])} for r in rows.values()]
        edges: list[dict] = []
        for g in genes:
            if g.get("gid"):
                edges.extend(self._similar_edges({"gid": g["gid"], "value": g.get("value") or ""}, new_docs))
        with self._db_lock:
            c = self._main()
            c.new_change()
            try:
                for label in ("CompetitorAd", "Review"):
                    lr = [r for r in rows.values() if r["label"] == label]
                    if lr:
                        self._bulk(c, f"UNWIND $rows AS r MERGE (n:{label} {{sid: r.sid}}) SET n.text = r.text, "
                                      "n.island = r.island, n.sentiment = r.sentiment, n.source_url = r.source_url, "
                                      "n.source = r.source", lr)
                c.query("COMMIT")
                for label in ("CompetitorAd", "Review"):
                    le = [e for e in edges if e["label"] == label]
                    if le:
                        self._bulk(c, f"UNWIND $rows AS r MATCH (x:{label} {{sid: r.a}}), (y:Gene {{gid: r.b}}) "
                                      "MERGE (x)-[e:SIMILAR_TO]->(y) SET e.score = r.score, e.shared = r.shared", le)
                c.query("CHANGE SUBMIT")
            except Exception:
                try:
                    c.query("CHANGE DELETE")
                except Exception:
                    pass
                raise
            finally:
                c.checkout()
        known = {d["sid"] for d in self._docs or []}
        self._docs = (self._docs or []) + [d for d in new_docs if d["sid"] not in known]
        return len(rows)

    async def export_seed_material(self, brief: Brief, island: str) -> str:
        try:
            return await asyncio.to_thread(self._export_sync, brief, island)
        except Exception as e:
            if self.strict:  # ResilientGeneBank wants the exception to fall back to memory
                raise
            log.warning("genebank(turingdb): export_seed_material failed: %s", e)
            return _brief_text(brief, island)

    def _export_sync(self, brief: Brief, island: str) -> str:
        parts = [_brief_text(brief, island)]
        for label, title in (("Review", "Customer reviews"), ("CompetitorAd", "Competitor ads")):
            rows, _ = self._read(
                f"MATCH (d:{label}) WHERE d.island = $island OR d.island = '' "
                "RETURN d.text AS text, d.source AS source, d.sentiment AS sentiment LIMIT 12",
                {"island": island})
            if rows:
                parts.append(f"## {title}")
                for r in rows:
                    src = f" [{r['source']}]" if r.get("source") else ""
                    parts.append(f"- {r.get('text')}{src}")
        pri = self._priors_sync(island, None, 3)
        if pri:
            parts.append(f"## Gene bank memory for {island} (win rate across all past runs; simulated judges)")
            for key, vals in pri.items():
                parts.append(f"- {key}: " + "; ".join(
                    f"\"{v['value']}\" ({v['win_rate']:.0%} of {v['n']})" for v in vals))
        return "\n".join(parts) + "\n"

    # ------------------------------------------------------------ extras
    def stats(self) -> dict[str, int]:
        out = {}
        for label in ("Run", "Generation", "Ad", "Gene", "Reaction", "Quote", "CompetitorAd", "Review"):
            rows, _ = self._read(f"MATCH (n:{label}) RETURN count(n) AS n")
            out[label] = _i(rows[0].get("n"), 0) if rows else 0
        return out

    def close(self) -> None:
        """No-op: the embedded engine lives for the whole process (it cannot be re-opened)."""


def _brief_text(brief: Brief, island: str) -> str:
    rules = "\n".join(f"- {r}" for r in brief.brand_rules)
    return (f"# Seed material for island: {island}\n"
            f"Product: {brief.product}\nBrand: {brief.brand}\nAudience: {brief.audience_notes}\n"
            f"## Brand rules\n{rules}\n")
