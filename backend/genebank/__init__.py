"""get_genebank(): pick the gene bank per GENEBANK env (auto | turingdb | memory).

auto/turingdb -> TuringGeneBank(<repo>/.turingdb) wrapped in ResilientGeneBank (every call falls back to
the JSON MemoryGeneBank on exception/timeout; the memory bank always shadows record_event so a fallback
has full data). memory -> MemoryGeneBank. Any construction error -> memory with a logged warning.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from backend.config import get_settings
from backend.genebank.memory import MemoryGeneBank
from backend.models import Brief, Event, Lesson, Run, Twin

log = logging.getLogger("darwin.genebank")


class ResilientGeneBank:
    """Primary (TuringDB) with a MemoryGeneBank shadow + fallback. Never raises."""

    def __init__(self, primary: Any, fallback: MemoryGeneBank, timeout_s: float = 20.0, max_failures: int = 3) -> None:
        self.primary = primary
        self.fallback = fallback
        self.timeout_s = timeout_s
        self.max_failures = max_failures
        self.failures = 0
        self.last_error: Optional[str] = None

    @property
    def name(self) -> str:
        return self.primary.name if self.primary is not None else self.fallback.name

    async def _call(self, method: str, *args: Any, **kw: Any) -> Any:
        if self.primary is not None:
            try:
                r = await asyncio.wait_for(getattr(self.primary, method)(*args, **kw), timeout=self.timeout_s)
                self.failures = 0
                return r
            except Exception as e:
                self.failures += 1
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                log.warning("gene bank %s.%s failed (%s); using memory fallback", self.primary.name, method, self.last_error)
                if self.failures >= self.max_failures:
                    log.warning("gene bank: disabling %s after %d failures", self.primary.name, self.failures)
                    self.primary = None
        return await getattr(self.fallback, method)(*args, **kw)

    async def record_event(self, ev: Event) -> None:
        await self.fallback.record_event(ev)
        if self.primary is not None:
            try:
                await asyncio.wait_for(self.primary.record_event(ev), timeout=self.timeout_s)
            except Exception as e:
                self.failures += 1
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                if self.failures >= self.max_failures:
                    log.warning("gene bank: disabling %s (record_event failing: %s)", self.primary.name, self.last_error)
                    self.primary = None

    async def commit_generation(self, run: Run, generation: int, island: str) -> str:
        if self.primary is not None:
            # keep the memory shadow's commit log too (cheap)
            await self.fallback.commit_generation(run, generation, island)
        return await self._call("commit_generation", run, generation, island)

    async def priors(self, island: str, audience: Optional[str] = None, limit: int = 8,
                     idea: Optional[str] = None) -> dict:
        if idea is None:
            return await self._call("priors", island, audience, limit)
        return await self._call("priors", island, audience, limit, idea=idea)

    async def fork(self, run_id: str, generation: int, new_run_id: str) -> Optional[str]:
        return await self._call("fork", run_id, generation, new_run_id)

    async def diff_islands(self, run_id: str, a: str, b: str) -> dict:
        return await self._call("diff_islands", run_id, a, b)

    async def query(self, name: str, cypher: Optional[str] = None) -> dict:
        try:
            from backend.genebank.turing import NAMED_QUERIES
        except Exception:  # pragma: no cover
            NAMED_QUERIES = {}
        if self.primary is not None and cypher and name not in NAMED_QUERIES:
            # A user's custom Cypher (typo, syntax error) must not count as an engine failure: that would
            # disable TuringDB for the whole process. Report the real error to the caller instead.
            try:
                return await asyncio.wait_for(self.primary.query(name, cypher), timeout=self.timeout_s)
            except Exception as e:
                return {"name": name, "cypher": cypher, "rows": [], "ms": 0.0, "backend": self.primary.name,
                        "error": f"{type(e).__name__}: {str(e)[:300]}"}
        return await self._call("query", name, cypher)

    async def add_seed_docs(self, docs: list[dict]) -> int:
        if self.primary is not None:
            await self.fallback.add_seed_docs(docs)
        return await self._call("add_seed_docs", docs)

    async def export_seed_material(self, brief: Brief, island: str) -> str:
        return await self._call("export_seed_material", brief, island)

    async def commit_research(self, run: Run) -> str:
        if self.primary is not None:
            # keep the memory shadow's research copy too, so a later fallback still has the dossier
            await self.fallback.commit_research(run)
        return await self._call("commit_research", run)

    async def prior_insights(self, island: str, limit: int = 8) -> list:
        return await self._call("prior_insights", island, limit)

    # ---- v3 cross-idea memory + graph view ------------------------------------------------------- #
    async def commit_lessons(self, run: Run, lessons: list[Lesson]) -> str:
        if self.primary is not None:
            # memory shadow keeps the lessons too, so a later fallback still remembers them
            await self.fallback.commit_lessons(run, lessons)
        return await self._call("commit_lessons", run, lessons)

    async def prior_lessons(self, islands: list[str], idea: str, exclude_run_id: Optional[str] = None,
                            limit: int = 12) -> list[Lesson]:
        return await self._call("prior_lessons", islands, idea, exclude_run_id, limit)

    async def cross_idea_stats(self, island: str) -> dict:
        return await self._call("cross_idea_stats", island)

    async def graph(self, scope: str = "all", run_id: Optional[str] = None, limit: int = 400) -> dict:
        return await self._call("graph", scope, run_id, limit)

    # ---- v4 persistent crowd twins (the memory shadow records crowd_assembled / twin_reacted too) ---- #
    async def twins(self, island: str, limit: int = 60, idea: str = "", context: str = "") -> list[Twin]:
        return await self._call("twins", island, limit, idea, context)


def get_genebank(mode: Optional[str] = None) -> Any:
    s = get_settings()
    mode = (mode or s.genebank_mode or "auto").lower()
    memory = MemoryGeneBank(s.runs_dir / "genebank.json")
    if mode == "memory":
        return memory
    try:
        from backend.genebank.turing import TuringGeneBank  # lazy: optional dependency

        s.turing_dir.mkdir(parents=True, exist_ok=True)
        primary = TuringGeneBank(str(s.turing_dir), strict=True)
        log.info("gene bank: TuringDB at %s", s.turing_dir)
        return ResilientGeneBank(primary, memory)
    except Exception as e:
        log.warning("gene bank: TuringDB unavailable (%s: %s); using memory gene bank",
                    type(e).__name__, str(e)[:200])
        return memory
