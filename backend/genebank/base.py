"""Gene bank interface — long-term memory across runs ("Evolution forgets. Our studio doesn't.").

Implementations: genebank/turing.py (TuringDB, graph + versioning) and genebank/memory.py
(JSON fallback at runs/genebank.json). get_genebank() in genebank/__init__.py picks one per
GENEBANK env (auto|turingdb|memory) and falls back to memory on any TuringDB failure.
All methods must be safe to call from asyncio code (wrap blocking DB calls in asyncio.to_thread).
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Iterable, Optional, Protocol

from backend.models import Ad, Brief, Event, Lesson, Reaction, Run, Twin

# priors format: {gene_key: [{"value": str, "win_rate": float, "n": int}, ...]} sorted by win_rate desc
Priors = dict[str, list[dict[str, Any]]]

# prior_insights format: [{"text", "category", "island", "provider", "fid", "wins", "total", "win_rate"}]
# sorted by win_rate desc, wins desc. win = an ad INSPIRED_BY the finding survived selection or became a
# finalist; loss = it was killed by a predator, culled or vetoed. Undecided ads are not counted.
Insights = list[dict[str, Any]]

# Research queries shared by both banks (the memory bank shows the same Cypher as pseudo-cypher).
PRIOR_INSIGHTS_CYPHER = (
    "MATCH (a:Ad)-[:INSPIRED_BY]->(f:Finding) WHERE a.island = $island AND a.fate IN $decided "
    "RETURN f.fid AS fid, f.text AS text, f.category AS category, f.island AS island, f.provider AS provider, "
    "count(a) AS total, sum(CASE WHEN a.fate IN $wins THEN 1 ELSE 0 END) AS wins"
)
WINNING_INSIGHTS_CYPHER = (
    "MATCH (a:Ad)-[:INSPIRED_BY]->(f:Finding) "
    "WHERE a.fate IN ['survived', 'finalist', 'killed_predator', 'culled', 'vetoed'] "
    "WITH a.island AS island, f.text AS insight, f.category AS category, f.provider AS provider, "
    "count(a) AS total, sum(CASE WHEN a.fate IN ['survived', 'finalist'] THEN 1 ELSE 0 END) AS wins, "
    "count(DISTINCT a.run_id) AS runs "
    "WHERE wins > 0 "
    "RETURN island, insight, category, provider, wins, total, 1.0 * wins / total AS win_rate, runs "
    "ORDER BY win_rate DESC, wins DESC LIMIT 30"
)
INSIGHTS_BY_ISLAND_CYPHER = (
    "MATCH (f:Finding)-[:ABOUT]->(i:Island) "
    "OPTIONAL MATCH (a:Ad)-[:INSPIRED_BY]->(f) "
    "RETURN i.name AS island, f.category AS category, f.text AS finding, f.provider AS provider, "
    "f.sourced AS sourced, f.dropped AS dropped, count(a) AS ads "
    "ORDER BY island, ads DESC LIMIT 200"
)

# --------------------------------------------------------------------------- #
# v3 cross-idea memory: lessons, cross-idea gene stats, graph view (CONTRACT §9)
# --------------------------------------------------------------------------- #

TRANSFER_KEYS = ["emotion", "format", "audience_lens"]  # gene keys whose values transfer across ideas
# Idea-specific gene keys (every key that is not transferable): their VALUES only make sense for the idea they were
# bred for, so mutation priors for these keys come only from runs of the SAME idea (CONTRACT §12, "no idea bleed").
IDEA_KEYS = ["hook", "angle", "visual_motif", "claim", "cta"]


def same_idea(a: Any, b: Any) -> bool:
    na, nb = " ".join(str(a or "").split()).lower(), " ".join(str(b or "").split()).lower()
    return bool(na) and na == nb


def restrict_priors(priors: dict, idea_priors: Optional[dict]) -> dict:
    """Transferable keys from `priors` (all ideas) + idea-specific keys ONLY from `idea_priors` (same idea)."""
    out = {k: v for k, v in (priors or {}).items() if k not in IDEA_KEYS}
    for k, v in (idea_priors or {}).items():
        if k in IDEA_KEYS and v:
            out[k] = v
    return out
GRAPH_NODE_TYPES = ["Idea", "Run", "Lesson", "Finding", "Source", "Competitor", "Ad", "Gene", "Island",
                    "IslandProfile", "Twin", "Verdict"]

PRIOR_LESSONS_CYPHER = (
    "MATCH (l:Lesson) WHERE l.run_id <> $exclude "
    "OPTIONAL MATCH (l)-[:EVIDENCED_BY]->(a:Ad) "
    "RETURN l.lid AS id, l.run_id AS run_id, l.idea AS idea, l.island AS island, l.polarity AS polarity, "
    "l.text AS text, l.gene_key AS gene_key, l.gene_value AS gene_value, l.wins AS wins, l.total AS total, "
    "l.source AS source, l.created_at AS created_at, collect(a.id) AS evidence_ad_ids"
)
CROSS_IDEA_STATS_CYPHER = (
    "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.island = $island AND a.fate IN $decided AND g.key IN $keys "
    "RETURN g.key AS key, g.value AS value, count(a) AS n, "
    "sum(CASE WHEN a.fate IN $wins THEN 1 ELSE 0 END) AS wins"
)
LESSONS_BY_ISLAND_CYPHER = (
    "MATCH (l:Lesson) OPTIONAL MATCH (l)-[:EVIDENCED_BY]->(a:Ad) "
    "RETURN l.island AS island, l.polarity AS polarity, l.text AS lesson, l.gene_key AS gene_key, "
    "l.gene_value AS gene_value, l.wins AS wins, l.total AS total, l.idea AS idea, l.run_id AS run_id, "
    "l.source AS source, count(a) AS evidence_ads ORDER BY island, wins DESC LIMIT 200"
)
CROSS_IDEA_GENES_CYPHER = (
    "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) "
    "WHERE g.key IN ['emotion', 'format', 'audience_lens'] "
    "AND a.fate IN ['survived', 'finalist', 'killed_predator', 'culled', 'vetoed'] "
    "WITH a.island AS island, g.key AS key, g.value AS value, count(a) AS n, "
    "sum(CASE WHEN a.fate IN ['survived', 'finalist'] THEN 1 ELSE 0 END) AS wins, "
    "count(DISTINCT a.run_id) AS runs, count(DISTINCT a.idea) AS ideas "
    "WHERE n >= 2 "
    "RETURN island, key, value, wins, n, 1.0 * wins / n AS win_rate, runs, ideas "
    "ORDER BY win_rate DESC, n DESC LIMIT 60"
)

# v4 persistent crowd twins (CONTRACT §10)
TWIN_MEMORY_CYPHER = (
    "MATCH (t:Twin)-[e:REACTED_TO]->(a:Ad) WITH t, count(DISTINCT e.run_id) AS runs WHERE runs >= 2 "
    "MATCH (t)-[e2:REACTED_TO]->(a2:Ad) "
    "RETURN t.tid AS twin_id, t.name AS name, t.island AS island, t.segment AS segment, t.runs_seen AS runs_seen, "
    "runs, a2.idea AS idea, avg(e2.score) AS avg_score, count(e2) AS reactions, "
    "sum(CASE WHEN e2.would = 'buy' THEN 1 ELSE 0 END) AS would_buy "
    "ORDER BY runs DESC, twin_id, idea LIMIT 200"
)
TWINS_CYPHER = (
    "MATCH (t:Twin) WHERE t.island = $island OPTIONAL MATCH (t)-[:DERIVED_FROM]->(f:Finding) "
    "RETURN t.tid AS id, t.island AS island, t.name AS name, t.age_band AS age_band, t.occupation AS occupation, "
    "t.segment AS segment, t.interests AS interests, t.values AS values, t.created_run_id AS created_run_id, "
    "t.idea_first_seen AS idea_first_seen, t.runs_seen AS runs_seen, t.last_seen AS last_seen, "
    "t.provenance AS provenance, collect(f.fid) AS finding_ids"
)
REACTED_EDGES_PER_TWIN = 3

# v5 Jev, the independent judge agent (CONTRACT §11): (Verdict)-[:JUDGES]->(Ad|Idea); v.gap = |crowd - jev/10|
CROWD_VS_JEV_CYPHER = (
    "MATCH (v:Verdict)-[:JUDGES]->(a:Ad) WHERE v.kind = 'ad' "
    "RETURN a.id AS ad_id, a.headline AS headline, a.island AS island, a.generation AS generation, "
    "a.run_id AS run_id, v.crowd AS crowd, v.score AS jev, v.gap AS gap, v.quote AS jev_quote, a.fate AS fate "
    "ORDER BY gap DESC LIMIT 25"
)
VERDICTS_PER_GRAPH = 0.08  # graph view: at most this share of the node limit is Verdict nodes


def verdict_row(run_id: str, kind: str, data: dict[str, Any], fitness: Optional[dict[str, Any]] = None
                ) -> Optional[dict[str, Any]]:
    """jev_feasibility / jev_scored event data -> Verdict node row (shared by both banks)."""
    try:
        score = round(float(data.get("score") or 0.0), 1)
    except (TypeError, ValueError):
        score = 0.0
    quote = _WS_RE.sub(" ", str(data.get("quote") or "")).strip()[:240]
    if kind == "feasibility":
        return {"vid": f"{run_id}:feasibility", "kind": "feasibility", "score": score,
                "verdict": str(data.get("verdict") or ""), "quote": quote, "run_id": run_id, "ad_id": "",
                "island": "", "crowd": -1.0, "gap": 0.0, "model": str(data.get("model") or "")}
    aid = str(data.get("ad_id") or "")
    if not aid:
        return None
    fit = fitness if fitness is not None else (data.get("fitness") or {})
    crowd = -1.0
    for k in ("mirofish", "local_crowd"):
        if k in fit:
            crowd = round(float(fit[k]), 4)
            break
    gap = round(abs(crowd - score / 10.0), 4) if crowd >= 0 else 0.0
    verdict = "strong" if score >= 7 else ("weak" if score < 4.5 else "ok")
    return {"vid": f"{run_id}:{aid}:jev", "kind": "ad", "score": score, "verdict": verdict, "quote": quote,
            "run_id": run_id, "ad_id": aid, "island": str(data.get("island") or ""), "crowd": crowd, "gap": gap,
            "model": str(data.get("model") or "")}  # graph view: at most this many REACTED_TO edges per twin (highest scores first)

_WS_RE = re.compile(r"\s+")
_TOK_RE = re.compile(r"[a-z0-9']+")
_PUNCT_RE = re.compile(r"[^a-z0-9' &/+-]+")


def norm_text(v: Any) -> str:
    return _WS_RE.sub(" ", str(v or "")).strip().lower()


def norm_gene_value(v: Any) -> str:
    """Cross-idea normalisation of a transferable gene value ("Nostalgic!" == "nostalgic")."""
    return _WS_RE.sub(" ", _PUNCT_RE.sub(" ", norm_text(v))).strip()


def lesson_strength(wins: int, total: int) -> float:
    """Evidence strength: distance of the smoothed win rate from a coin flip, times log(1 + n)."""
    total = max(0, int(total or 0))
    wins = min(max(0, int(wins or 0)), total) if total else 0
    p = (wins + 1) / (total + 2)
    return abs(p - 0.5) * 2.0 * math.log1p(total) + 0.05


def _tokens(text: str) -> set[str]:
    return {t for t in _TOK_RE.findall(norm_text(text)) if len(t) > 2}


def rank_lessons(rows: Iterable[dict[str, Any]], islands: list[str], idea: str,
                 exclude_run_id: Optional[str] = None, limit: int = 12, now: Optional[float] = None) -> list[Lesson]:
    """Shared by both banks. rows: lesson dicts (Lesson fields + created_at; island "" = global).
    Keeps lessons from OTHER runs about one of `islands` or global; score = evidence strength x island
    match (1.0 island, 0.8 global) x recency (half weight after ~3 days) x 0.9 for the same idea (prefer
    transfer); near-identical texts (token Jaccard >= 0.8) are deduped keeping the best."""
    now = now or time.time()
    want = {i for i in islands or []}
    same_idea = norm_text(idea)
    scored: list[tuple[float, dict[str, Any]]] = []
    seen_ids: set[str] = set()
    for r in rows:
        lid = str(r.get("id") or r.get("lid") or "")
        if not lid or lid in seen_ids or not str(r.get("text") or "").strip():
            continue
        if exclude_run_id and r.get("run_id") == exclude_run_id:
            continue
        isl = r.get("island") or ""
        if isl and want and isl not in want:
            continue
        seen_ids.add(lid)
        s = lesson_strength(r.get("wins") or 0, r.get("total") or 0)
        s *= 1.0 if isl else 0.8
        age_h = max(0.0, (now - float(r.get("created_at") or now)) / 3600.0)
        s *= 0.5 + 0.5 * math.exp(-age_h / 72.0)
        if same_idea and norm_text(r.get("idea")) == same_idea:
            s *= 0.9
        scored.append((s, r))
    scored.sort(key=lambda x: (-x[0], -float(x[1].get("created_at") or 0), str(x[1].get("text"))))
    out: list[Lesson] = []
    kept: list[set[str]] = []
    for _, r in scored:
        toks = _tokens(r.get("text") or "")
        if any(toks and k and len(toks & k) / len(toks | k) >= 0.8 for k in kept):
            continue
        kept.append(toks)
        out.append(lesson_from_row(r))
        if len(out) >= max(1, int(limit)):
            break
    return out


def lesson_from_row(r: dict[str, Any]) -> Lesson:
    pol = r.get("polarity") if r.get("polarity") in ("works", "fails") else "works"
    src = r.get("source") if r.get("source") in ("llm_distilled", "synthetic") else "llm_distilled"
    return Lesson(id=str(r.get("id") or r.get("lid")), run_id=str(r.get("run_id") or ""), idea=str(r.get("idea") or ""),
                  island=r.get("island") or None, polarity=pol, text=str(r.get("text") or ""),
                  gene_key=r.get("gene_key") or None, gene_value=r.get("gene_value") or None,
                  wins=int(r.get("wins") or 0), total=int(r.get("total") or 0),
                  evidence_ad_ids=[str(x) for x in (r.get("evidence_ad_ids") or []) if x], source=src)


def cross_stats_from_rows(rows: Iterable[dict[str, Any]], limit: int = 8) -> dict[str, list[dict[str, Any]]]:
    """rows {key, value, n, wins} (any value spelling) -> {key: [{value, win_rate, n, wins}]} merged by
    normalised value, sorted by smoothed win rate then n. win_rate is raw wins / n."""
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key, n = r.get("key"), int(r.get("n") or 0)
        nv = norm_gene_value(r.get("value"))
        if key not in TRANSFER_KEYS or not nv or n <= 0:
            continue
        cur = agg.setdefault((key, nv), {"value": nv, "n": 0, "wins": 0})
        cur["n"] += n
        cur["wins"] += int(r.get("wins") or 0)
    out: dict[str, list[dict[str, Any]]] = {}
    for (key, _), x in agg.items():
        x["win_rate"] = round(x["wins"] / x["n"], 4)
        out.setdefault(key, []).append(x)
    for key in out:
        out[key].sort(key=lambda x: (-(x["wins"] + 1) / (x["n"] + 2), -x["n"], x["value"]))
        out[key] = out[key][: max(1, int(limit))]
    return out


def twin_from_row(r: dict[str, Any]) -> Optional[Twin]:
    """Row (TuringDB columns / memory dict; interests may be a '; '-joined string) -> Twin, or None."""
    tid = str(r.get("id") or r.get("tid") or "")
    if not tid or not r.get("island"):
        return None
    ints = r.get("interests") or []
    if isinstance(ints, str):
        ints = [x.strip() for x in ints.split(";") if x.strip()]
    try:
        rs = int(r.get("runs_seen") or 0)
    except (TypeError, ValueError):
        rs = 0
    try:
        ls = float(r.get("last_seen") or 0.0)
    except (TypeError, ValueError):
        ls = 0.0
    kw: dict[str, Any] = {}
    if r.get("provenance"):
        kw["provenance"] = str(r["provenance"])
    return Twin(id=tid, island=str(r["island"]), name=str(r.get("name") or "twin"), age_band=str(r.get("age_band") or ""),
                occupation=str(r.get("occupation") or ""), segment=str(r.get("segment") or ""),
                interests=[str(x) for x in ints if x], values=str(r.get("values") or ""),
                created_run_id=str(r.get("created_run_id") or ""), idea_first_seen=str(r.get("idea_first_seen") or ""),
                finding_ids=[str(x) for x in (r.get("finding_ids") or []) if x], runs_seen=rs, last_seen=ls, **kw)


def rank_twins(twins: Iterable[Twin], idea: str = "", context: str = "", limit: int = 60,
               now: Optional[float] = None) -> list[Twin]:
    """Shared by both banks. Relevance = keyword overlap between the twin (interests, segment, occupation,
    values) and the idea + research context, plus recency (half weight after ~3 days) and a small bonus for
    twins that already judged several runs. Deterministic (ties by id)."""
    now = now or time.time()
    want = _tokens(f"{idea} {context}")
    scored: list[tuple[float, str, Twin]] = []
    for t in twins:
        toks = _tokens(" ".join([*t.interests, t.segment, t.occupation, t.values]))
        overlap = len(toks & want) / math.sqrt(len(toks)) if toks and want else 0.0
        age_h = max(0.0, (now - float(t.last_seen or 0.0)) / 3600.0) if t.last_seen else 1e6
        s = overlap + 0.6 * math.exp(-age_h / 72.0) + 0.05 * min(int(t.runs_seen or 0), 5)
        scored.append((s, t.id, t))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [t for _, _, t in scored[: max(0, int(limit))]]


def pick_reacted(rows: Iterable[dict[str, Any]], per_twin: int = REACTED_EDGES_PER_TWIN) -> list[dict[str, Any]]:
    """rows {twin, ad, score, would} -> at most `per_twin` rows per twin (highest score first)."""
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(str(r.get("twin")), []).append(r)
    out: list[dict[str, Any]] = []
    for tid in sorted(by):
        rs = sorted(by[tid], key=lambda r: (-float(r.get("score") or 0.0), str(r.get("ad"))))
        out.extend(rs[:per_twin])
    return out


def _short(v: Any, n: int) -> str:
    s = _WS_RE.sub(" ", str(v or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def graph_label(ntype: str, p: dict[str, Any]) -> str:
    """Short human text for a graph node."""
    if ntype == "Ad":
        h, sp = _short(p.get("headline"), 50), _short(p.get("species_name"), 30)
        return f"{h} ({sp})" if h and sp else (h or sp or str(p.get("id") or ""))
    if ntype == "Lesson":
        return _short(f"{p.get('polarity') or 'works'}: {p.get('text') or ''}", 70)
    if ntype in ("Finding", "Idea"):
        return _short(p.get("text"), 60)
    if ntype == "Gene":
        return _short(f"{p.get('key')}: {p.get('value')}", 60)
    if ntype == "Source":
        return _short(p.get("title") or p.get("url"), 50)
    if ntype == "Competitor":
        return _short(p.get("name"), 40)
    if ntype == "Island":
        return str(p.get("name") or "")
    if ntype == "IslandProfile":
        return f"{p.get('island')} profile"
    if ntype == "Run":
        return str(p.get("id") or "")
    if ntype == "Verdict":
        what = "idea" if p.get("kind") == "feasibility" else "ad"
        return _short(f"Jev {p.get('score')}/10 ({what}): {p.get('quote') or p.get('verdict') or ''}", 70)
    if ntype == "Twin":
        bits = ", ".join(x for x in (str(p.get("name") or "twin"), str(p.get("age_band") or "")) if x)
        seg = _short(p.get("segment"), 30)
        return _short(f"{bits} · {seg}" if seg else bits, 50)
    return _short(p.get("name") or p.get("id"), 40)


def graph_props(p: dict[str, Any], n: int = 300) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (p or {}).items():
        if isinstance(v, str) and len(v) > n:
            v = v[: n - 1] + "…"
        elif isinstance(v, list):
            v = [x[:n] if isinstance(x, str) else x for x in v[:50]]
        out[str(k)] = v
    return out


def graph_payload(nodes: dict[str, dict[str, Any]], edges: list[dict[str, str]], cypher: str, ms: float,
                  backend: str, limit: int) -> dict[str, Any]:
    """Finalise a graph payload: drop dangling edges/duplicates, count types."""
    ids = set(nodes)
    seen: set[tuple[str, str, str]] = set()
    es = []
    for e in edges:
        k = (e["source"], e["target"], e["type"])
        if e["source"] in ids and e["target"] in ids and k not in seen:
            seen.add(k)
            row = {"source": e["source"], "target": e["target"], "type": e["type"]}
            if e.get("props"):
                row["props"] = e["props"]  # e.g. REACTED_TO {score, would, run_id}
            es.append(row)
    counts: dict[str, int] = {}
    for n in nodes.values():
        counts[n["type"]] = counts.get(n["type"], 0) + 1
    ecounts: dict[str, int] = {}
    for e in es:
        ecounts[e["type"]] = ecounts.get(e["type"], 0) + 1
    return {"nodes": list(nodes.values()), "edges": es, "cypher": cypher, "ms": round(ms, 2), "backend": backend,
            "counts": counts, "edge_counts": ecounts, "limit": limit, "truncated": False}


class GeneBank(Protocol):
    name: str  # "turingdb" | "memory"

    async def record_event(self, ev: Event) -> None:
        """Mirror relevant events (ad_born incl. inspired_by, ad_scored, ad_killed, ad_culled, predator_verdict,
        finals_imported, research_*, brief_derived, human_* incl. human_drop_finding / human_approve_research)
        into the bank. Must never raise into the evolution loop."""
        ...

    async def commit_generation(self, run: Run, generation: int, island: str) -> str:
        """Commit the state after a generation on the island's branch. Returns a commit id (or pseudo id)."""
        ...

    async def priors(self, island: str, audience: Optional[str] = None, limit: int = 8,
                     idea: Optional[str] = None) -> Priors:
        """Gene win-rates across ALL runs for this island/audience. win = ad survived selection
        (or was elite/finalist); loss = killed by predator/selection. With `idea`, the idea-specific keys
        (IDEA_KEYS) only count ads of runs that explored the SAME idea; TRANSFER_KEYS still span all ideas."""
        ...

    async def fork(self, run_id: str, generation: int, new_run_id: str) -> Optional[str]:
        """Branch from the commit of `generation` for a forked run. Returns new branch name."""
        ...

    async def diff_islands(self, run_id: str, a: str, b: str) -> dict[str, Any]:
        """{a, b, genes: {gene_key: {a_top: [..], b_top: [..], split: bool}}, cypher}"""
        ...

    async def query(self, name: str, cypher: Optional[str] = None) -> dict[str, Any]:
        """Named stage queries (e.g. 'hooks_japan_not_uk') or custom Cypher. {cypher, rows, ms, backend}"""
        ...

    async def add_seed_docs(self, docs: list[dict[str, Any]]) -> int:
        """CompetitorAd / Review nodes from Firecrawl or sample data. Returns count added."""
        ...

    async def export_seed_material(self, brief: Brief, island: str) -> str:
        """Text bundle (brief, audience notes, research findings/competitors/profile of the latest run that
        explored brief.idea, prior insights, reviews, competitor ads, winning genes) for seeding."""
        ...

    async def commit_research(self, run: Run) -> str:
        """Write run.research (plus research_* events already recorded) as ONE commit: Idea, Source,
        Finding, Competitor, IslandProfile nodes and their edges. Returns a commit id (or pseudo id)."""
        ...

    async def prior_insights(self, island: str, limit: int = 8) -> Insights:
        """Research findings whose inspired ads won vs died on this island, across ALL runs (see Insights)."""
        ...

    # ---- v3: cross-idea memory + graph view (CONTRACT §9) ---------------------------------------- #
    async def commit_lessons(self, run: Run, lessons: list[Lesson]) -> str:
        """ONE change: Lesson nodes + (Run)-[:LEARNED]->(Lesson), (Lesson)-[:ABOUT]->(Island),
        (Lesson)-[:EVIDENCED_BY]->(Ad), (Lesson)-[:ABOUT_GENE]->(Gene). Returns a commit id."""
        ...

    async def prior_lessons(self, islands: list[str], idea: str, exclude_run_id: Optional[str] = None,
                            limit: int = 12) -> list[Lesson]:
        """Lessons from OTHER runs ranked by evidence strength, island match and recency (rank_lessons)."""
        ...

    async def cross_idea_stats(self, island: str) -> dict[str, list[dict[str, Any]]]:
        """{gene_key: [{value, win_rate, n, wins}]} for TRANSFER_KEYS across ALL runs/ideas."""
        ...

    async def graph(self, scope: str = "all", run_id: Optional[str] = None, limit: int = 400) -> dict[str, Any]:
        """{nodes: [{id, type, label, props}], edges: [{source, target, type, props?}], cypher, ms, backend, counts}"""
        ...

    # ---- v4: persistent crowd twins (CONTRACT §10) ------------------------------------------------ #
    async def twins(self, island: str, limit: int = 60, idea: str = "", context: str = "") -> list[Twin]:
        """Stored twins of `island` (from every earlier run), best first per rank_twins (relevance to the
        idea + research context, recency). Twins are written from crowd_assembled events (record_event) and
        flushed with the generation commit; their reactions from twin_reacted events."""
        ...
