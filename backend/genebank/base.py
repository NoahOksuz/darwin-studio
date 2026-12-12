"""Gene bank interface — long-term memory across runs ("Evolution forgets. Our studio doesn't.").

Implementations: genebank/turing.py (TuringDB, graph + versioning) and genebank/memory.py
(JSON fallback at runs/genebank.json). get_genebank() in genebank/__init__.py picks one per
GENEBANK env (auto|turingdb|memory) and falls back to memory on any TuringDB failure.
All methods must be safe to call from asyncio code (wrap blocking DB calls in asyncio.to_thread).
"""
from __future__ import annotations

from typing import Any, Optional, Protocol

from backend.models import Ad, Brief, Event, Reaction, Run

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

    async def priors(self, island: str, audience: Optional[str] = None, limit: int = 8) -> Priors:
        """Gene win-rates across ALL runs for this island/audience. win = ad survived selection
        (or was elite/finalist); loss = killed by predator/selection."""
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
