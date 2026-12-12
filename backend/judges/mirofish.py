"""MiroFish judge adapter — a simulated social crowd (OASIS agents) reacting to our ads.

MiroFish (https://github.com/666ghj/MiroFish) is AGPL-3.0. We run it as a SEPARATE,
unmodified service and only (a) call its HTTP API and (b) edit its JSON data file
`simulation_config.json` on the shared uploads volume. No MiroFish code lives here.
See docs/research/mirofish.md (verified API) and docs/MIROFISH.md (setup + caveats).

Env:
  MIROFISH_URL          e.g. http://localhost:5001   (unset -> judge unavailable)
  MIROFISH_DATA_DIR     MiroFish `backend/uploads` dir on our filesystem (bind mount)
  MIROFISH_ROUNDS       rounds per evaluation (default 6)
  MIROFISH_TIMEOUT_S    max seconds for one evaluation run (default 300)
  MIROFISH_SETUP_TIMEOUT_S  max seconds for the one-time per-island setup (default 900)
  MIROFISH_PLATFORM     twitter | reddit (default twitter)

Any failure or timeout raises MiroFishUnavailable; the engine then falls back to
LocalCrowd and labels the generation accordingly.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from backend.judges.base import FeedCallback
from backend.models import SOURCE_LABELS, Ad, Brief, JudgeKind, Reaction

log = logging.getLogger("darwin.mirofish")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_PATH = REPO_ROOT / "runs" / "mirofish_cache.json"
HEADERS = {"Accept-Language": "en"}  # must be exactly "en" (anything else -> Chinese)

AD_TAG_RE = re.compile(r"\[ad:([A-Za-z0-9_\-]+)\]")

ISLAND_AUDIENCE: dict[str, str] = {
    "UK": "British social media users: dry humour, understatement, love of local high-street cafés, "
          "commuting in the cold and rain, sceptical of hype and hard sells.",
    "Japan": "Japanese social media users: appreciation for seasonal limited editions (kisetsu gentei), "
             "craftsmanship, aesthetics and politeness; konbini and café culture; dislike of loud self-promotion.",
    "US": "American social media users: enthusiasm, convenience, bold flavours, coffee-chain loyalty, "
          "personal stories and social proof, quick to share what they like.",
}

POS_WORDS = {
    "love", "loved", "loving", "great", "amazing", "awesome", "delicious", "cozy", "cosy", "warm",
    "beautiful", "perfect", "best", "nice", "lovely", "want", "need", "try", "trying", "yum", "yummy",
    "excited", "fun", "funny", "charming", "brilliant", "fantastic", "good", "favourite", "favorite",
    "wonderful", "tasty", "recommend", "craving", "sweet", "happy", "enjoy", "adore", "gorgeous", "cute",
}
NEG_WORDS = {
    "hate", "bad", "boring", "awful", "terrible", "worst", "annoying", "cringe", "fake", "overpriced",
    "expensive", "gross", "disgusting", "meh", "spam", "misleading", "lie", "lies", "scam", "ugly",
    "bland", "pointless", "stupid", "dislike", "disappointed", "disappointing", "ridiculous", "tacky",
    "pushy", "manipulative", "unhealthy", "no", "never",
}


class MiroFishUnavailable(RuntimeError):
    """MiroFish could not produce a result (unset, down, error, timeout). Engine falls back."""


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested directly)
# --------------------------------------------------------------------------- #


def ad_post_content(ad: Ad) -> str:
    """The text we inject as a round-0 post. The trailing tag lets us match posts back to ads."""
    return f"{ad.headline.strip()}\n\n{ad.script.strip()}\n\n[ad:{ad.id}]"


def lexicon_sentiment(texts: list[str]) -> float:
    """Very simple lexicon sentiment in [-1, 1]; 0 when there is no signal."""
    pos = neg = 0
    for t in texts:
        for w in re.findall(r"[a-z']+", (t or "").lower()):
            if w in POS_WORDS:
                pos += 1
            elif w in NEG_WORDS:
                neg += 1
    if pos + neg == 0:
        return 0.0
    return (pos - neg) / (pos + neg)


def raw_spread(m: dict[str, float]) -> float:
    return m.get("reposts", 0) * 3 + m.get("quotes", 0) * 3 + m.get("comments", 0) * 2 + m.get("likes", 0)


def score_from_metrics(raw: float, batch_max_raw: float, sentiment: float, dislikes: float = 0.0) -> tuple[float, float]:
    """Return (normalised spread 0..1, fitness 0..1).

    spread = log1p(raw) / log1p(max(batch max, 10)) — relative to the best ad in the batch
    but with a floor of 10 so a batch where nothing spreads doesn't hand out 1.0s.
    fitness = 0.75 * spread + 0.25 * sentiment mapped to 0..1, minus a small dislike penalty.
    """
    denom = math.log1p(max(batch_max_raw, 10.0))
    spread = min(1.0, math.log1p(max(raw, 0.0)) / denom) if denom > 0 else 0.0
    senti01 = (max(-1.0, min(1.0, sentiment)) + 1.0) / 2.0
    fitness = 0.75 * spread + 0.25 * senti01 - min(0.15, 0.03 * dislikes)
    return round(spread, 4), round(max(0.0, min(1.0, fitness)), 4)


def patch_simulation_config(cfg: dict[str, Any], ads: list[Ad], rounds: int) -> dict[str, Any]:
    """Inject our ads as round-0 posts and make every agent active in every simulated hour.

    Research note gotchas: a short run starts at hour 0 (off-peak) and agents default to
    active 8..22, so without this patch nobody reacts. Twitter initial actions are keyed by
    agent, so every ad MUST have a distinct poster_agent_id.
    """
    agents = cfg.get("agent_configs") or []
    if not agents:
        raise MiroFishUnavailable("simulation_config.json has no agent_configs")
    if len(ads) > len(agents) - 1:
        # keep at least one non-poster agent to react
        raise MiroFishUnavailable(f"only {len(agents)} agents for {len(ads)} ads (need distinct posters + audience)")

    for a in agents:
        a["active_hours"] = list(range(24))
        try:
            a["activity_level"] = max(float(a.get("activity_level", 0.0) or 0.0), 0.8)
        except (TypeError, ValueError):
            a["activity_level"] = 0.8

    n = len(agents)
    tc = cfg.setdefault("time_config", {})
    tc["off_peak_hours"] = []
    tc["agents_per_hour_min"] = max(1, min(10, n))
    tc["agents_per_hour_max"] = max(tc["agents_per_hour_min"], min(20, n))

    # Similar-influence posters so no ad gets an unfair megaphone: sort by influence, take a run.
    def infl(a: dict[str, Any]) -> float:
        try:
            return float(a.get("influence_weight", 1.0) or 1.0)
        except (TypeError, ValueError):
            return 1.0

    posters = sorted(agents, key=infl)[: len(ads)]
    ec = cfg.setdefault("event_config", {})
    ec["initial_posts"] = [
        {
            "content": ad_post_content(ad),
            "poster_type": p.get("entity_type", "Person"),
            "poster_agent_id": p.get("agent_id", i),
        }
        for i, (ad, p) in enumerate(zip(ads, posters))
    ]
    ids = [ip["poster_agent_id"] for ip in ec["initial_posts"]]
    if len(set(map(str, ids))) != len(ids):
        raise MiroFishUnavailable("poster_agent_id collision in simulation_config.json")
    cfg["darwin_studio_patch"] = {"rounds": rounds, "patched_at": time.time(), "ads": [a.id for a in ads]}
    return cfg


def attribute(
    ads: list[Ad], posts: list[dict[str, Any]], comments_by_post: dict[Any, list[dict[str, Any]]],
    actions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Map raw MiroFish/OASIS rows to per-ad counts. Returns {ad_id: {found, post_id, metrics, texts, events}}."""
    by_tag: dict[str, dict[str, Any]] = {}
    for p in posts:
        if p.get("original_post_id") is not None:
            continue
        m = AD_TAG_RE.search(p.get("content") or "")
        if m and m.group(1) not in by_tag:
            by_tag[m.group(1)] = p
    content_index = {ad_post_content(a): a.id for a in ads}
    for p in posts:  # fallback: exact content match
        aid = content_index.get(p.get("content") or "")
        if aid and aid not in by_tag and p.get("original_post_id") is None:
            by_tag[aid] = p

    post_to_ad = {by_tag[a.id]["post_id"]: a.id for a in ads if a.id in by_tag}
    out: dict[str, dict[str, Any]] = {}
    for a in ads:
        row = by_tag.get(a.id)
        if row is None:
            out[a.id] = {"found": False, "post_id": None,
                         "metrics": {"likes": 0, "reposts": 0, "quotes": 0, "comments": 0, "dislikes": 0},
                         "texts": [], "events": []}
            continue
        pid = row["post_id"]
        children = [p for p in posts if p.get("original_post_id") == pid]
        quotes = [p for p in children if p.get("quote_content")]
        reposts = [p for p in children if not p.get("quote_content")]
        comments = comments_by_post.get(pid, [])
        texts = [q.get("quote_content") or "" for q in quotes] + [c.get("content") or "" for c in comments]
        out[a.id] = {
            "found": True, "post_id": pid,
            "metrics": {
                "likes": int(row.get("num_likes") or 0),
                "dislikes": int(row.get("num_dislikes") or 0),
                "reposts": len(reposts),
                "quotes": len(quotes),
                "comments": len(comments),
            },
            "texts": [t for t in texts if t.strip()],
            "events": [],
        }

    # Feed events from the action log (who did what to which ad), for the live wall.
    for act in actions:
        if act.get("success") is False:
            continue
        at = (act.get("action_type") or "").upper()
        args = act.get("action_args") or {}
        target = None
        for k in ("post_id", "quoted_id"):
            if args.get(k) in post_to_ad:
                target = post_to_ad[args[k]]
                break
        if target is None:
            for k in ("original_content", "post_content", "content"):
                m = AD_TAG_RE.search(str(args.get(k) or ""))
                if m and m.group(1) in out:
                    target = m.group(1)
                    break
        if target is None:
            continue
        actor = act.get("agent_name") or f"agent {act.get('agent_id')}"
        if at == "REPOST":
            ev = ("repost", "reposted")
        elif at == "QUOTE_POST":
            ev = ("reply", str(args.get("quote_content") or args.get("content") or "quoted"))
        elif at == "CREATE_COMMENT":
            ev = ("reply", str(args.get("content") or "commented"))
        elif at == "LIKE_POST":
            ev = ("like", "liked")
        elif at == "DISLIKE_POST":
            ev = ("ignore", "disliked")
        else:
            continue
        out[target]["events"].append((actor, ev[0], ev[1], act.get("round_num")))
    return out


# --------------------------------------------------------------------------- #
# The judge
# --------------------------------------------------------------------------- #


class MiroFishJudge:
    kind: JudgeKind = "mirofish"
    label: str = SOURCE_LABELS["mirofish"]

    def __init__(
        self,
        base_url: Optional[str] = None,
        data_dir: Optional[str | Path] = None,
        cache_path: Optional[str | Path] = None,
        *,
        rounds: Optional[int] = None,
        timeout_s: Optional[float] = None,
        setup_timeout_s: Optional[float] = None,
        platform: Optional[str] = None,
        poll_interval_s: float = 4.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        max_feed_events: int = 40,
    ) -> None:
        self.base_url = (base_url if base_url is not None else os.getenv("MIROFISH_URL", "")).rstrip("/")
        dd = data_dir if data_dir is not None else os.getenv("MIROFISH_DATA_DIR", "")
        if not dd:
            vend = REPO_ROOT / "vendor" / "MiroFish" / "backend" / "uploads"
            dd = str(vend) if vend.exists() else ""
        self.data_dir = Path(dd) if dd else None
        self.cache_path = Path(cache_path) if cache_path else DEFAULT_CACHE_PATH
        self.rounds = int(rounds if rounds is not None else os.getenv("MIROFISH_ROUNDS", "6"))
        self.timeout_s = float(timeout_s if timeout_s is not None else os.getenv("MIROFISH_TIMEOUT_S", "300"))
        self.setup_timeout_s = float(
            setup_timeout_s if setup_timeout_s is not None else os.getenv("MIROFISH_SETUP_TIMEOUT_S", "900"))
        self.platform = (platform or os.getenv("MIROFISH_PLATFORM", "twitter")).lower()
        if self.platform not in ("twitter", "reddit"):
            self.platform = "twitter"
        self.poll_interval_s = poll_interval_s
        self.transport = transport
        self.max_feed_events = max_feed_events
        self.last_timings: dict[str, float] = {}
        self._island_locks: dict[str, asyncio.Lock] = {}
        self._cache_lock = asyncio.Lock()
        self._setup_tasks: dict[str, asyncio.Task] = {}
        self.last_setup_error: dict[str, str] = {}

    # ---------------- plumbing ---------------- #

    def _client(self, timeout: float = 30.0) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"base_url": self.base_url, "headers": HEADERS, "timeout": timeout}
        if self.transport is not None:
            kw["transport"] = self.transport
        return httpx.AsyncClient(**kw)

    @staticmethod
    def _data(r: httpx.Response) -> dict[str, Any]:
        try:
            j = r.json()
        except ValueError:
            raise MiroFishUnavailable(f"non-JSON response {r.status_code} from {r.request.url.path}")
        if not isinstance(j, dict) or not j.get("success"):
            err = j.get("error") if isinstance(j, dict) else None
            raise MiroFishUnavailable(f"{r.request.url.path} failed ({r.status_code}): {str(err)[:200]}")
        return j.get("data") or {}

    async def _sleep(self) -> None:
        await asyncio.sleep(self.poll_interval_s)

    def _stage(self, name: str, t0: float) -> None:
        dt = round(time.monotonic() - t0, 3)
        self.last_timings[name] = dt
        log.info("mirofish stage %s took %.2fs", name, dt)

    def _sim_dir(self, sim_id: str) -> Path:
        assert self.data_dir is not None
        d = self.data_dir
        if d.name != "simulations":  # accept either .../uploads or .../uploads/simulations
            d = d / "simulations"
        return d / sim_id

    def _config_path(self, sim_id: str) -> Path:
        return self._sim_dir(sim_id) / "simulation_config.json"

    # ---------------- availability ---------------- #

    async def available(self) -> bool:
        if not self.base_url:
            return False
        try:
            async with self._client(timeout=3.0) as c:
                r = await c.get("/health")
            return r.status_code == 200 and (r.json() or {}).get("status") == "ok"
        except Exception:
            return False

    # ---------------- cache ---------------- #

    def _cache_key(self, island: str, brief: Brief) -> str:
        h = hashlib.sha1(f"{brief.product}|{brief.brand}|{brief.audience_notes}".encode()).hexdigest()[:10]
        return f"{self.base_url}|{island}|{h}"

    def _read_cache(self) -> dict[str, Any]:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    async def _write_cache_entry(self, key: str, entry: dict[str, Any]) -> None:
        async with self._cache_lock:
            cache = self._read_cache()
            cache[key] = entry
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache, indent=2), encoding="utf-8")
            tmp.replace(self.cache_path)

    # ---------------- setup (once per island) ---------------- #

    async def _seed_document(self, island: str, brief: Brief) -> str:
        parts = [
            f"# Market brief: {brief.product} by {brief.brand}",
            f"## Market: {island}",
            ISLAND_AUDIENCE.get(island, f"Social media users in {island}."),
            "## Audience notes",
            brief.audience_notes,
            "## Brand rules",
            "\n".join(f"- {r}" for r in brief.brand_rules),
        ]
        try:
            from backend import genebank as gb_mod  # type: ignore

            get_gb = getattr(gb_mod, "get_genebank", None)
            if get_gb is not None:
                gb = get_gb()
                if inspect.isawaitable(gb):
                    gb = await gb
                fn = getattr(gb, "export_seed_material", None)
                if fn is not None:
                    extra = await asyncio.wait_for(fn(brief, island), timeout=20)
                    if extra:
                        parts += ["## Seed material (gene bank: reviews, competitor ads, winning genes)", str(extra)]
        except Exception as e:  # gene bank is optional for seeding
            log.info("mirofish: no gene-bank seed material (%s)", type(e).__name__)
        return "\n\n".join(p for p in parts if p)

    async def _prepare_island(self, c: httpx.AsyncClient, island: str, brief: Brief) -> dict[str, Any]:
        deadline = time.monotonic() + self.setup_timeout_s

        def check_deadline(stage: str) -> None:
            if time.monotonic() > deadline:
                raise MiroFishUnavailable(f"setup timeout during {stage} after {self.setup_timeout_s:.0f}s")

        t0 = time.monotonic()
        doc = await self._seed_document(island, brief)
        requirement = (f"Simulate how social media users in {island} react to, share and discuss "
                       f"advertisements for {brief.product} by {brief.brand}.")
        r = await c.post(
            "/api/graph/ontology/generate",
            data={"simulation_requirement": requirement, "project_name": f"darwin-{island}",
                  "additional_context": f"Audience market: {island}"},
            files={"files": (f"darwin_{island}_brief.md", doc.encode("utf-8"), "text/markdown")},
            timeout=240.0,
        )
        project_id = self._data(r)["project_id"]
        self._stage("ontology", t0)

        t0 = time.monotonic()
        d = self._data(await c.post("/api/graph/build", json={"project_id": project_id}))
        graph_id = d.get("graph_id") if d.get("reused") else None
        task_id = d.get("task_id")
        while not graph_id:
            check_deadline("graph build")
            t = self._data(await c.get(f"/api/graph/task/{task_id}"))
            st = t.get("status")
            if st == "completed":
                graph_id = (t.get("result") or {}).get("graph_id")
                if not graph_id:
                    raise MiroFishUnavailable("graph build completed without graph_id")
            elif st == "failed":
                raise MiroFishUnavailable(f"graph build failed: {str(t.get('error'))[:200]}")
            else:
                await self._sleep()
        self._stage("graph_build", t0)

        t0 = time.monotonic()
        d = self._data(await c.post("/api/simulation/create", json={
            "project_id": project_id, "graph_id": graph_id, "enable_twitter": True, "enable_reddit": True}))
        sim_id = d["simulation_id"]
        self._stage("create", t0)

        t0 = time.monotonic()
        p = self._data(await c.post("/api/simulation/prepare", json={"simulation_id": sim_id}, timeout=120.0))
        task_id = p.get("task_id")
        while not (p.get("already_prepared") or p.get("status") in ("ready", "completed")):
            if p.get("status") == "failed":
                raise MiroFishUnavailable(f"prepare failed: {str(p.get('error'))[:200]}")
            check_deadline("prepare")
            await self._sleep()
            p = self._data(await c.post("/api/simulation/prepare/status",
                                        json={"task_id": task_id, "simulation_id": sim_id}))
        self._stage("prepare", t0)

        entry = {"project_id": project_id, "graph_id": graph_id, "simulation_id": sim_id,
                 "island": island, "prepared_at": time.time(),
                 "timings": {k: self.last_timings[k] for k in ("ontology", "graph_build", "create", "prepare")}}
        await self._write_cache_entry(self._cache_key(island, brief), entry)
        return entry

    async def _ensure_island(self, c: httpx.AsyncClient, island: str, brief: Brief) -> dict[str, Any]:
        entry = self._read_cache().get(self._cache_key(island, brief))
        if entry and self._config_path(entry["simulation_id"]).exists():
            self.last_timings["setup_cached"] = 0.0
            return entry
        return await self._prepare_island(c, island, brief)

    def is_warm(self, island: str, brief: Brief) -> bool:
        """True if the one-time island setup is cached (evaluate() will go straight to the run)."""
        if self.data_dir is None:
            return False
        try:
            entry = self._read_cache().get(self._cache_key(island, brief))
            return bool(entry and self._config_path(entry["simulation_id"]).exists())
        except Exception:
            return False

    async def warm(self, island: str, brief: Brief) -> dict[str, Any]:
        """Run (or reuse) the one-time setup for an island, bounded by MIROFISH_SETUP_TIMEOUT_S.
        Fills the cache so later evaluate() calls only pay for the simulation itself."""
        if not self.base_url:
            raise MiroFishUnavailable("MIROFISH_URL not set")
        if self.data_dir is None or not self.data_dir.exists():
            raise MiroFishUnavailable("MIROFISH_DATA_DIR not set or missing (needed to inject ad posts)")
        lock = self._island_locks.setdefault(island, asyncio.Lock())
        async with lock, self._client() as c:
            return await asyncio.wait_for(self._ensure_island(c, island, brief), timeout=self.setup_timeout_s + 60)

    async def _warm_quiet(self, island: str, brief: Brief) -> None:
        try:
            await self.warm(island, brief)
            self.last_setup_error.pop(island, None)
        except Exception as e:
            self.last_setup_error[island] = f"{type(e).__name__}: {str(e)[:200]}"
            log.warning("mirofish background setup for %s failed: %s", island, self.last_setup_error[island])

    def warm_in_background(self, island: str, brief: Brief) -> bool:
        """Start the island setup as a background task (survives the engine's fallback). Returns True
        if a setup is running (new or already in flight)."""
        t = self._setup_tasks.get(island)
        if t is not None and not t.done():
            return True
        if self.last_setup_error.get(island):
            return False  # do not burn Zep/LLM credits every generation; rerun scripts/mirofish_warmup.py
        try:
            self._setup_tasks[island] = asyncio.create_task(self._warm_quiet(island, brief),
                                                            name=f"mirofish-setup-{island}")
        except RuntimeError:  # no running loop
            return False
        return True

    # ---------------- per-evaluation run ---------------- #

    async def _paged(self, c: httpx.AsyncClient, path: str, key: str, params: dict[str, Any],
                     limit: int, max_items: int = 5000) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        off = 0
        while len(out) < max_items:
            d = self._data(await c.get(path, params={**params, "limit": limit, "offset": off}))
            rows = d.get(key) or []
            out += rows
            off += len(rows)
            total = d.get("total")
            if not rows or len(rows) < limit or (total is not None and off >= int(total)):
                break
        return out

    async def _run(self, c: httpx.AsyncClient, sim_id: str, ads: list[Ad]) -> dict[str, Any]:
        t0 = time.monotonic()
        cfg_path = self._config_path(sim_id)
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception as e:
            raise MiroFishUnavailable(f"cannot read {cfg_path.name}: {type(e).__name__}")
        cfg = patch_simulation_config(cfg, ads, self.rounds)
        tmp = cfg_path.with_suffix(".darwin.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(cfg_path)
        self._stage("patch_config", t0)

        t0 = time.monotonic()
        self._data(await c.post("/api/simulation/start", json={
            "simulation_id": sim_id, "platform": self.platform, "max_rounds": self.rounds,
            "enable_graph_memory_update": False, "force": True}))
        deadline = time.monotonic() + self.timeout_s
        status: dict[str, Any] = {}
        try:
            while True:
                status = self._data(await c.get(f"/api/simulation/{sim_id}/run-status"))
                rs = status.get("runner_status")
                if status.get(f"{self.platform}_completed") or rs in ("completed", "stopped"):
                    break
                if rs == "failed":
                    raise MiroFishUnavailable(f"simulation failed: {str(status.get('error'))[:200]}")
                if time.monotonic() > deadline:
                    raise MiroFishUnavailable(f"simulation timeout after {self.timeout_s:.0f}s "
                                              f"(round {status.get('current_round')}/{status.get('total_rounds')})")
                await self._sleep()
            self._stage("simulate", t0)

            t0 = time.monotonic()
            posts = await self._paged(c, f"/api/simulation/{sim_id}/posts", "posts",
                                      {"platform": self.platform}, limit=200)
            actions = await self._paged(c, f"/api/simulation/{sim_id}/actions", "actions",
                                        {"platform": self.platform}, limit=1000)
            comments_by_post: dict[Any, list[dict[str, Any]]] = {}
            if self.platform == "reddit":
                for p in posts:
                    m = AD_TAG_RE.search(p.get("content") or "")
                    if m and p.get("original_post_id") is None:
                        comments_by_post[p["post_id"]] = await self._paged(
                            c, f"/api/simulation/{sim_id}/comments", "comments",
                            {"platform": "reddit", "post_id": p["post_id"]}, limit=200)
            self._stage("fetch_results", t0)
        finally:
            t1 = time.monotonic()
            try:
                await c.post("/api/simulation/close-env", json={"simulation_id": sim_id, "timeout": 30}, timeout=40.0)
            except Exception as e:
                log.warning("mirofish close-env failed: %s", type(e).__name__)
            self._stage("close_env", t1)
        rounds_done = int(status.get(f"{self.platform}_current_round") or status.get("current_round") or self.rounds)
        return {"posts": posts, "actions": actions, "comments": comments_by_post, "rounds": rounds_done}

    async def evaluate(
        self, ads: list[Ad], island: str, brief: Brief, on_feed: Optional[FeedCallback] = None,
    ) -> list[Reaction]:
        if not ads:
            return []
        if not self.base_url:
            raise MiroFishUnavailable("MIROFISH_URL not set")
        if self.data_dir is None or not self.data_dir.exists():
            raise MiroFishUnavailable("MIROFISH_DATA_DIR not set or missing (needed to inject ad posts)")
        self.last_timings = {}
        lock = self._island_locks.setdefault(island, asyncio.Lock())
        t_all = time.monotonic()
        try:
            async with lock, self._client() as c:
                entry = await self._ensure_island(c, island, brief)
                sim_id = entry["simulation_id"]
                res = await self._run(c, sim_id, ads)
        except MiroFishUnavailable:
            raise
        except Exception as e:  # network errors, KeyErrors on unexpected payloads, ...
            raise MiroFishUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e
        finally:
            self._stage("total", t_all)

        attr = attribute(ads, res["posts"], res["comments"], res["actions"])
        if not any(v["found"] for v in attr.values()):
            raise MiroFishUnavailable("none of the injected ad posts were found in the simulation output")

        raws = {aid: raw_spread(v["metrics"]) for aid, v in attr.items()}
        batch_max = max(raws.values()) if raws else 0.0
        provenance = f"MiroFish sim {sim_id}, {res['rounds']} rounds"
        reactions: list[Reaction] = []
        feed_budget = self.max_feed_events
        for ad in ads:
            v = attr[ad.id]
            m = v["metrics"]
            senti = lexicon_sentiment(v["texts"]) if v["texts"] else 0.0
            spread, fitness = score_from_metrics(raws[ad.id], batch_max, senti, m.get("dislikes", 0))
            quote = None
            if v["texts"]:
                quote = max(v["texts"], key=lambda t: (lexicon_sentiment([t]), len(t)))[:240]
            elif not v["found"]:
                quote = "post not found in simulation output (scored 0 reach)"
            reactions.append(Reaction(
                ad_id=ad.id, judge=self.label, judge_kind=self.kind, island=island,
                score=fitness,
                metrics={"spread": spread, "likes": float(m["likes"]), "reposts": float(m["reposts"]),
                         "quotes": float(m["quotes"]), "comments": float(m["comments"]),
                         "sentiment": round(senti, 4), "dislikes": float(m.get("dislikes", 0)),
                         "raw_spread": float(raws[ad.id])},
                quote=quote, persona=f"MiroFish crowd ({island})", provenance=provenance, simulated=True,
            ))
            if on_feed is not None:
                # reposts/replies first (the interesting ones), then likes
                evs = sorted(v["events"], key=lambda e: {"reply": 0, "repost": 1}.get(e[1], 2))
                for actor, action, text, _rnd in evs[:6]:
                    if feed_budget <= 0:
                        break
                    feed_budget -= 1
                    try:
                        await on_feed(ad.id, island, str(actor), action, str(text)[:280])
                    except Exception as e:
                        log.warning("mirofish on_feed callback failed: %s", type(e).__name__)
        log.info("mirofish %s %s timings %s", island, sim_id, self.last_timings)
        return reactions
