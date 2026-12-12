"""MemoryGeneBank — JSON fallback gene bank persisted to runs/genebank.json.

Gene fate bookkeeping per island & gene value:
  win  = the ad was kept by selection (elite/parent), rescued, or became a finalist
  loss = the ad was killed by a predator, culled by selection or vetoed
win_rate = (wins + 1) / (n + 2)   (Laplace-smoothed)
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

from backend.config import get_settings
from backend.models import GENE_KEYS, Brief, Event, Run

log = logging.getLogger("darwin.genebank.memory")

NAMED_QUERIES = {
    "hooks_japan_not_uk": ("MATCH (a:Ad {island:'Japan'})-[:HAS_GENE]->(g:Gene {key:'hook'}) WHERE a.fate='win' "
                           "AND NOT EXISTS { MATCH (b:Ad {island:'UK'})-[:HAS_GENE]->(g) WHERE b.fate='win' } "
                           "RETURN g.value, count(a) AS wins ORDER BY wins DESC"),
    "top_genes": "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.fate='win' RETURN g.key, g.value, a.island, count(a) AS wins ORDER BY wins DESC LIMIT 25",
    "graveyard": "MATCH (a:Ad)-[:KILLED_BY]->(p:Predator) RETURN p.kind, a.cause_of_death, count(a) AS deaths ORDER BY deaths DESC",
    "deadly_genes": "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.fate='loss' RETURN g.key, g.value, count(a) AS deaths ORDER BY deaths DESC LIMIT 20",
    "island_split": "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene) WHERE a.fate='win' RETURN g.key, g.value, collect(DISTINCT a.island) AS islands",
    "lineage": "MATCH p=(child:Ad)-[:CHILD_OF*1..6]->(ancestor:Ad) RETURN child.id, [n IN nodes(p) | n.id] AS lineage LIMIT 50",
}


class MemoryGeneBank:
    name = "memory"

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else get_settings().runs_dir / "genebank.json"
        self.data: dict[str, Any] = {"genes": {}, "ads": {}, "commits": {}, "branches": {}, "seed_docs": [], "fates": {}}
        self._load()
        self._dirty = False

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        try:
            if self.path.exists():
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    self.data.update(d)
        except Exception as e:
            log.warning("genebank.json unreadable (%s); starting fresh", e)

    def _write(self, text: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        except Exception as e:
            log.warning("genebank save failed: %s", e)

    def save(self) -> None:
        self._write(json.dumps(self.data, ensure_ascii=False))
        self._dirty = False

    async def asave(self) -> None:
        text = json.dumps(self.data, ensure_ascii=False)  # serialise on the loop thread (no races)
        self._dirty = False
        await asyncio.to_thread(self._write, text)

    # ------------------------------------------------------------------ bookkeeping
    def _key(self, run_id: str, ad_id: str) -> str:
        return f"{run_id}:{ad_id}"

    def _fate(self, run_id: str, ad_id: str, fate: str) -> None:
        k = self._key(run_id, ad_id)
        ad = self.data["ads"].get(k)
        if not ad:
            return
        prev = self.data["fates"].get(k)
        if prev == fate:
            return
        island = ad["island"]
        genes = self.data["genes"].setdefault(island, {})
        for gk in GENE_KEYS:
            v = ad["genome"].get(gk)
            if not v:
                continue
            rec = genes.setdefault(gk, {}).setdefault(v, {"wins": 0, "losses": 0, "runs": []})
            if prev == "win":
                rec["wins"] -= 1
            elif prev == "loss":
                rec["losses"] -= 1
            if fate == "win":
                rec["wins"] += 1
            else:
                rec["losses"] += 1
            if run_id not in rec["runs"]:
                rec["runs"].append(run_id)
        self.data["fates"][k] = fate
        ad["fate"] = fate
        self._dirty = True

    async def record_event(self, ev: Event) -> None:
        try:
            d = ev.data or {}
            t = ev.type
            if t == "ad_born":
                a = d["ad"]
                self.data["ads"][self._key(ev.run_id, a["id"])] = {
                    "id": a["id"], "run_id": ev.run_id, "island": a["island"], "generation": a["generation"],
                    "genome": a["genome"], "parents": a.get("parents", []), "origin": a.get("origin"),
                    "fitness": {}, "fate": None, "cause_of_death": None}
            elif t == "ad_scored":
                ad = self.data["ads"].get(self._key(ev.run_id, d.get("ad_id")))
                if ad:
                    ad["fitness"].update(d.get("fitness") or {})
            elif t in ("ad_killed", "ad_culled"):
                ad = self.data["ads"].get(self._key(ev.run_id, d.get("ad_id")))
                if ad:
                    ad["cause_of_death"] = d.get("cause_of_death")
                    ad["killed_by"] = d.get("killed_by") or "selection"
                self._fate(ev.run_id, d.get("ad_id"), "loss")
            elif t == "human_veto":
                for aid in d.get("lineage_ad_ids") or []:
                    self._fate(ev.run_id, aid, "loss")
            elif t == "human_rescue":
                self._fate(ev.run_id, d.get("ad_id"), "win")
            elif t == "selection_done":
                for aid in (d.get("elites") or []) + (d.get("parents") or []):
                    self._fate(ev.run_id, aid, "win")
            elif t == "finals_started":
                for aid in (d.get("finals") or {}).get("finalist_ids", []):
                    self._fate(ev.run_id, aid, "win")
            elif t in ("run_finished", "finals_imported"):
                self.save()
        except Exception as e:  # never raise into the loop
            log.warning("memory genebank record_event(%s) failed: %s", ev.type, e)

    async def commit_generation(self, run: Run, generation: int, island: str) -> str:
        ids = sorted(a.id + a.status.value for a in run.ads.values() if a.generation == generation and a.island == island)
        cid = "mem-" + hashlib.sha1(("|".join(ids) + run.id + str(generation)).encode()).hexdigest()[:10]
        self.data["commits"].setdefault(run.id, {}).setdefault(island, []).append(
            {"generation": generation, "commit_id": cid, "ts": time.time()})
        await self.asave()
        return cid

    async def priors(self, island: str, audience: Optional[str] = None, limit: int = 8) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for gk, values in (self.data["genes"].get(island) or {}).items():
            rows = []
            for v, rec in values.items():
                n = rec["wins"] + rec["losses"]
                if n <= 0:
                    continue
                rows.append({"value": v, "win_rate": round((rec["wins"] + 1) / (n + 2), 4), "n": n})
            rows.sort(key=lambda r: (-r["win_rate"], -r["n"], r["value"]))
            out[gk] = rows[:limit]
        return out

    async def fork(self, run_id: str, generation: int, new_run_id: str) -> Optional[str]:
        branch = f"{new_run_id}@{run_id}/gen{generation}"
        self.data["branches"][new_run_id] = {"parent": run_id, "generation": generation, "branch": branch}
        await self.asave()
        return branch

    def _latest_gen(self, run_id: str) -> Optional[int]:
        gens = [c["generation"] for isl in (self.data["commits"].get(run_id) or {}).values() for c in isl]
        return max(gens) if gens else None

    def _top_values(self, run_id: str, island: str, generation: Optional[int], gene: str, k: int = 3) -> list[str]:
        counts: dict[str, float] = {}
        for ad in self.data["ads"].values():
            if ad["run_id"] != run_id or ad["island"] != island:
                continue
            if generation is not None and ad["generation"] != generation:
                continue
            if ad.get("fate") != "win":
                continue
            v = ad["genome"].get(gene)
            f = max(ad.get("fitness", {}).values(), default=0.5)
            counts[v] = counts.get(v, 0) + 0.5 + f
        return [v for v, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:k]]

    async def diff_islands(self, run_id: str, a: str, b: str) -> dict[str, Any]:
        gen = self._latest_gen(run_id)
        genes = {}
        for gk in GENE_KEYS:
            at, bt = self._top_values(run_id, a, gen, gk), self._top_values(run_id, b, gen, gk)
            genes[gk] = {"a_top": at, "b_top": bt, "split": bool(at and bt and at[0] != bt[0])}
        cypher = (f"MATCH (x:Ad {{run:'{run_id}', island:'{a}', generation:{gen}}})-[:HAS_GENE]->(g:Gene) "
                  f"WHERE x.fate='win' WITH g.key AS k, collect(g.value) AS a_top "
                  f"MATCH (y:Ad {{run:'{run_id}', island:'{b}', generation:{gen}}})-[:HAS_GENE]->(h:Gene {{key:k}}) "
                  f"WHERE y.fate='win' RETURN k, a_top, collect(h.value) AS b_top")
        return {"a": a, "b": b, "generation": gen, "genes": genes, "cypher": cypher, "backend": self.name}

    def _gene_stats(self, island: Optional[str] = None) -> list[dict]:
        rows = []
        for isl, genes in self.data["genes"].items():
            if island and isl != island:
                continue
            for gk, values in genes.items():
                for v, rec in values.items():
                    n = rec["wins"] + rec["losses"]
                    rows.append({"island": isl, "gene": gk, "value": v, "wins": rec["wins"], "losses": rec["losses"],
                                 "win_rate": round((rec["wins"] + 1) / (n + 2), 3) if n else 0.5,
                                 "runs": len(rec.get("runs", []))})
        return rows

    async def query(self, name: str, cypher: Optional[str] = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        rows: list[Any] = []
        note = None
        if name == "hooks_japan_not_uk" or name.startswith("hooks_") and "_not_" in name:
            parts = name[len("hooks_"):].split("_not_") if name != "hooks_japan_not_uk" else ["japan", "uk"]
            isl = {i.lower(): i for i in self.data["genes"].keys()}
            a, b = isl.get(parts[0].lower(), parts[0]), isl.get(parts[1].lower(), parts[1])
            wins_b = {r["value"] for r in self._gene_stats(b) if r["gene"] == "hook" and r["wins"] > 0}
            rows = [{"hook": r["value"], "wins": r["wins"], "win_rate": r["win_rate"]}
                    for r in self._gene_stats(a) if r["gene"] == "hook" and r["wins"] > 0 and r["value"] not in wins_b]
            rows.sort(key=lambda r: -r["wins"])
            q = NAMED_QUERIES["hooks_japan_not_uk"].replace("'Japan'", f"'{a}'").replace("'UK'", f"'{b}'")
        elif name == "top_genes":
            rows = sorted((r for r in self._gene_stats() if r["wins"] > 0), key=lambda r: -r["wins"])[:25]
            q = NAMED_QUERIES["top_genes"]
        elif name == "deadly_genes":
            rows = sorted((r for r in self._gene_stats() if r["losses"] > 0), key=lambda r: -r["losses"])[:20]
            q = NAMED_QUERIES["deadly_genes"]
        elif name == "graveyard":
            agg: dict[tuple, int] = {}
            for ad in self.data["ads"].values():
                if ad.get("cause_of_death"):
                    key = (ad.get("killed_by") or "selection", ad["cause_of_death"][:90])
                    agg[key] = agg.get(key, 0) + 1
            rows = [{"killed_by": k[0], "cause": k[1], "deaths": n} for k, n in sorted(agg.items(), key=lambda kv: -kv[1])[:25]]
            q = NAMED_QUERIES["graveyard"]
        elif name == "island_split":
            by: dict[tuple, set] = {}
            for r in self._gene_stats():
                if r["wins"] > 0:
                    by.setdefault((r["gene"], r["value"]), set()).add(r["island"])
            rows = [{"gene": k[0], "value": k[1], "islands": sorted(v)} for k, v in by.items() if len(v) == 1][:40]
            q = NAMED_QUERIES["island_split"]
        elif name == "lineage":
            for ad in list(self.data["ads"].values())[-200:]:
                if ad.get("parents"):
                    rows.append({"child": ad["id"], "parents": ad["parents"], "island": ad["island"]})
            rows = rows[-50:]
            q = NAMED_QUERIES["lineage"]
        else:
            q = cypher or ""
            note = "custom Cypher needs the TuringDB backend; memory gene bank only answers named queries"
        ms = round((time.perf_counter() - t0) * 1000, 2)
        out = {"name": name, "cypher": q, "rows": rows, "ms": ms, "backend": self.name}
        if note:
            out["note"] = note
        return out

    async def add_seed_docs(self, docs: list[dict[str, Any]]) -> int:
        self.data["seed_docs"].extend(docs or [])
        await self.asave()
        return len(docs or [])

    async def export_seed_material(self, brief: Brief, island: str) -> str:
        pri = await self.priors(island, limit=5)
        lines = [f"# Seed material for {island}", f"Product: {brief.product}", f"Brand: {brief.brand}",
                 f"Audience: {brief.audience_notes}", "Brand rules: " + "; ".join(brief.brand_rules), ""]
        docs = [d for d in self.data["seed_docs"] if not d.get("island") or d.get("island") == island][:20]
        if docs:
            lines.append("## Reviews and competitor ads")
            for d in docs:
                src = f" [{d['source']}]" if d.get("source") else ""
                lines.append(f"- [{d.get('kind', d.get('type', 'doc'))}] {str(d.get('text') or d.get('title') or d)[:300]}{src}")
            lines.append("")
        if pri:
            lines.append("## Winning genes from past runs")
            for gk, rows in pri.items():
                if rows:
                    lines.append(f"- {gk}: " + "; ".join(f"{r['value']} ({r['win_rate']:.2f}, n={r['n']})" for r in rows[:3]))
        return "\n".join(lines)
