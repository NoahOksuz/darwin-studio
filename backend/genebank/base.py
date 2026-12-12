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


class GeneBank(Protocol):
    name: str  # "turingdb" | "memory"

    async def record_event(self, ev: Event) -> None:
        """Mirror relevant events (ad_born, ad_scored, ad_killed, ad_culled, predator_verdict,
        finals_imported, human_*) into the bank. Must never raise into the evolution loop."""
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
        """Text bundle (brief, audience notes, reviews, competitor ads, winning genes) for MiroFish seeding."""
        ...
