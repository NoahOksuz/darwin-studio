"""Offline tests for the MiroFish adapter: a fake MiroFish API via httpx.MockTransport + temp data dir."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from backend.judges.mirofish import (
    AD_TAG_RE, MiroFishJudge, MiroFishUnavailable, ad_post_content, lexicon_sentiment,
    patch_simulation_config, score_from_metrics,
)
from backend.models import SOURCE_LABELS, Ad, Brief, Genome

SIM = "sim_test1"


def make_ad(i: int) -> Ad:
    g = Genome(hook=f"hook{i}", angle="a", emotion="warm", format="story", visual_motif="cup",
               claim="made fresh", cta="visit", audience_lens="commuters")
    return Ad(id=f"ad_{i:04d}", run_id="run_t", generation=0, island="UK", genome=g,
              headline=f"Headline {i}", script=f"Script number {i}.", species_name="Espresso testus")


class FakeMiroFish:
    """Stateful fake of the verified MiroFish HTTP API."""

    def __init__(self, data_dir: Path, n_agents: int = 12, never_complete: bool = False):
        self.data_dir = data_dir
        self.n_agents = n_agents
        self.never_complete = never_complete
        self.calls: list[str] = []
        self.headers_ok = True
        self.started_with: dict | None = None
        self.posts: list[dict] = []
        self.actions: list[dict] = []
        self.polls = 0

    def ok(self, data):
        return httpx.Response(200, json={"success": True, "data": data})

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.headers.get("accept-language") != "en":
            self.headers_ok = False
        path = req.url.path
        self.calls.append(f"{req.method} {path}")
        if path == "/health":
            return httpx.Response(200, json={"status": "ok", "service": "MiroFish Backend"})
        if path == "/api/graph/ontology/generate":
            assert b"simulation_requirement" in req.content and b"darwin_UK_brief.md" in req.content
            return self.ok({"project_id": "proj_1", "ontology": {}})
        if path == "/api/graph/build":
            return self.ok({"project_id": "proj_1", "task_id": "task_g"})
        if path == "/api/graph/task/task_g":
            self.polls += 1
            if self.polls < 2:
                return self.ok({"status": "processing", "progress": 50})
            return self.ok({"status": "completed", "result": {"graph_id": "graph_1"}})
        if path == "/api/simulation/create":
            return self.ok({"simulation_id": SIM, "status": "created"})
        if path == "/api/simulation/prepare":
            d = self.data_dir / "simulations" / SIM
            d.mkdir(parents=True, exist_ok=True)
            cfg = {
                "agent_configs": [
                    {"agent_id": i, "entity_type": "Person", "active_hours": list(range(8, 23)),
                     "activity_level": 0.3, "influence_weight": 1.0 + i / 10}
                    for i in range(self.n_agents)
                ],
                "time_config": {"off_peak_hours": [0, 1, 2, 3, 4, 5], "agents_per_hour_min": 2,
                                "agents_per_hour_max": 4},
                "event_config": {"initial_posts": [], "hot_topics": ["coffee"]},
            }
            (d / "simulation_config.json").write_text(json.dumps(cfg))
            return self.ok({"simulation_id": SIM, "task_id": "task_p", "status": "preparing"})
        if path == "/api/simulation/prepare/status":
            return self.ok({"status": "ready", "progress": 100})
        if path == "/api/simulation/start":
            self.started_with = json.loads(req.content)
            cfg = json.loads((self.data_dir / "simulations" / SIM / "simulation_config.json").read_text())
            self._simulate(cfg["event_config"]["initial_posts"])
            return self.ok({"simulation_id": SIM, "runner_status": "running", "force_restarted": True})
        if path == f"/api/simulation/{SIM}/run-status":
            if self.never_complete:
                return self.ok({"runner_status": "running", "current_round": 1, "total_rounds": 6,
                                "twitter_completed": False})
            return self.ok({"runner_status": "running", "current_round": 6, "twitter_current_round": 6,
                            "total_rounds": 6, "twitter_completed": True})
        if path == f"/api/simulation/{SIM}/posts":
            lim, off = int(req.url.params["limit"]), int(req.url.params["offset"])
            rows = list(reversed(self.posts))  # DESC like the real API
            page = rows[off:off + lim]
            return self.ok({"platform": "twitter", "total": len(rows), "count": len(page), "posts": page})
        if path == f"/api/simulation/{SIM}/actions":
            off = int(req.url.params["offset"])
            page = self.actions[off:]
            return self.ok({"count": len(page), "actions": page})
        if path == "/api/simulation/close-env":
            return self.ok({"message": "closed"})
        return httpx.Response(404, json={"success": False, "error": f"no route {path}"})

    def _simulate(self, initial_posts: list[dict]) -> None:
        """Ad 0 goes viral (reposts + a positive quote), ad 1 gets likes, ad 2 gets a negative quote."""
        self.posts, self.actions = [], []
        pid = 100
        for ip in initial_posts:
            pid += 1
            self.posts.append({"post_id": pid, "user_id": ip["poster_agent_id"], "original_post_id": None,
                               "content": ip["content"], "quote_content": None, "num_likes": 0,
                               "num_dislikes": 0, "num_shares": 0})
        ad_posts = list(self.posts)
        nxt = 500

        def child(orig, quote=None, agent=9):
            nonlocal nxt
            nxt += 1
            self.posts.append({"post_id": nxt, "user_id": agent, "original_post_id": orig["post_id"],
                               "content": orig["content"], "quote_content": quote, "num_likes": 0,
                               "num_dislikes": 0, "num_shares": 0})
            self.actions.append({"round_num": 2, "agent_id": agent, "agent_name": f"Agent{agent}",
                                 "action_type": "QUOTE_POST" if quote else "REPOST",
                                 "action_args": {"post_id": orig["post_id"], "quote_content": quote},
                                 "success": True})

        if len(ad_posts) > 0:
            a0 = ad_posts[0]
            for k in range(4):
                child(a0, agent=8 + k % 3)
            child(a0, quote="I love this, so cozy and warm!")
            a0["num_likes"] = 5
            a0["num_shares"] = 5
        if len(ad_posts) > 1:
            ad_posts[1]["num_likes"] = 3
            self.actions.append({"round_num": 1, "agent_id": 7, "agent_name": "Agent7", "action_type": "LIKE_POST",
                                 "action_args": {"post_id": ad_posts[1]["post_id"]}, "success": True})
        if len(ad_posts) > 2:
            child(ad_posts[2], quote="boring and overpriced, cringe")
            ad_posts[2]["num_dislikes"] = 2


def judge_for(tmp_path: Path, fake: FakeMiroFish, **kw) -> MiroFishJudge:
    return MiroFishJudge(base_url="http://mirofish.test", data_dir=tmp_path / "uploads",
                         cache_path=tmp_path / "runs" / "mirofish_cache.json", poll_interval_s=0,
                         transport=httpx.MockTransport(fake.handler), **kw)


@pytest.fixture
def uploads(tmp_path: Path) -> Path:
    (tmp_path / "uploads" / "simulations").mkdir(parents=True)
    return tmp_path / "uploads"


# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_available_false_without_url(monkeypatch):
    monkeypatch.delenv("MIROFISH_URL", raising=False)
    j = MiroFishJudge()
    assert j.base_url == ""
    assert await j.available() is False
    with pytest.raises(MiroFishUnavailable):
        await j.evaluate([make_ad(0)], "UK", Brief())


@pytest.mark.asyncio
async def test_available_true_with_fake(tmp_path, uploads):
    fake = FakeMiroFish(uploads)
    assert await judge_for(tmp_path, fake).available() is True
    assert fake.calls == ["GET /health"]


@pytest.mark.asyncio
async def test_full_evaluate_sequence_patch_and_scores(tmp_path, uploads):
    fake = FakeMiroFish(uploads)
    j = judge_for(tmp_path, fake, rounds=6)
    ads = [make_ad(i) for i in range(4)]
    feed: list[tuple] = []

    async def on_feed(ad_id, island, actor, action, text):
        feed.append((ad_id, island, actor, action, text))

    reactions = await j.evaluate(ads, "UK", Brief(), on_feed=on_feed)

    # call sequence
    seq = [c for c in fake.calls]
    expected_order = ["POST /api/graph/ontology/generate", "POST /api/graph/build", "GET /api/graph/task/task_g",
                      "POST /api/simulation/create", "POST /api/simulation/prepare",
                      "POST /api/simulation/start", f"GET /api/simulation/{SIM}/run-status",
                      f"GET /api/simulation/{SIM}/posts", f"GET /api/simulation/{SIM}/actions",
                      "POST /api/simulation/close-env"]
    idx = [seq.index(c) for c in expected_order]
    assert idx == sorted(idx), seq
    assert fake.headers_ok, "every call must send Accept-Language: en"
    assert fake.started_with == {"simulation_id": SIM, "platform": "twitter", "max_rounds": 6,
                                 "enable_graph_memory_update": False, "force": True}

    # config patch
    cfg = json.loads((uploads / "simulations" / SIM / "simulation_config.json").read_text())
    ips = cfg["event_config"]["initial_posts"]
    assert len(ips) == 4
    assert len({p["poster_agent_id"] for p in ips}) == 4
    for ad, ip in zip(ads, ips):
        assert ip["content"] == ad_post_content(ad)
        assert ad.headline in ip["content"] and ad.script in ip["content"]
        assert AD_TAG_RE.search(ip["content"]).group(1) == ad.id
    assert all(a["active_hours"] == list(range(24)) for a in cfg["agent_configs"])
    assert all(a["activity_level"] >= 0.8 for a in cfg["agent_configs"])
    assert cfg["time_config"]["off_peak_hours"] == []
    assert cfg["event_config"]["hot_topics"] == ["coffee"]  # untouched

    # attribution + scores
    by = {r.ad_id: r for r in reactions}
    assert len(reactions) == 4
    for r in reactions:
        assert 0.0 <= r.score <= 1.0
        assert r.judge == SOURCE_LABELS["mirofish"] and r.judge_kind == "mirofish"
        assert r.simulated is True and r.island == "UK"
        assert r.provenance == f"MiroFish sim {SIM}, 6 rounds"
        for k in ("spread", "likes", "reposts", "quotes", "comments", "sentiment"):
            assert k in r.metrics
        assert 0.0 <= r.metrics["spread"] <= 1.0
    a0, a1, a2, a3 = (by[a.id] for a in ads)
    assert a0.metrics["reposts"] == 4 and a0.metrics["quotes"] == 1 and a0.metrics["likes"] == 5
    assert a0.metrics["sentiment"] > 0 and "love" in a0.quote
    assert a1.metrics["likes"] == 3 and a1.metrics["reposts"] == 0
    assert a2.metrics["quotes"] == 1 and a2.metrics["sentiment"] < 0
    assert a3.metrics["spread"] == 0.0
    assert a0.score > a1.score > a3.score
    assert a0.score > a2.score

    # feed events
    actions = {(f[0], f[3]) for f in feed}
    assert (ads[0].id, "repost") in actions and (ads[0].id, "reply") in actions
    assert (ads[1].id, "like") in actions
    assert all(f[1] == "UK" for f in feed)

    # cache + timings
    cache = json.loads((tmp_path / "runs" / "mirofish_cache.json").read_text())
    entry = next(iter(cache.values()))
    assert entry["project_id"] == "proj_1" and entry["graph_id"] == "graph_1" and entry["simulation_id"] == SIM
    for stage in ("ontology", "graph_build", "prepare", "simulate", "fetch_results", "total"):
        assert stage in j.last_timings


@pytest.mark.asyncio
async def test_second_evaluate_reuses_cached_simulation(tmp_path, uploads):
    fake = FakeMiroFish(uploads)
    j = judge_for(tmp_path, fake)
    await j.evaluate([make_ad(0), make_ad(1)], "UK", Brief())
    fake.calls.clear()
    j2 = judge_for(tmp_path, fake)  # fresh instance, cache from disk
    r = await j2.evaluate([make_ad(5), make_ad(6)], "UK", Brief())
    assert len(r) == 2
    assert "POST /api/graph/ontology/generate" not in fake.calls
    assert "POST /api/simulation/prepare" not in fake.calls
    assert "POST /api/simulation/start" in fake.calls


@pytest.mark.asyncio
async def test_timeout_raises_unavailable_and_closes_env(tmp_path, uploads):
    fake = FakeMiroFish(uploads, never_complete=True)
    j = judge_for(tmp_path, fake, timeout_s=0.05)
    j.poll_interval_s = 0.01
    with pytest.raises(MiroFishUnavailable, match="timeout"):
        await j.evaluate([make_ad(0)], "UK", Brief())
    assert fake.calls[-1] == "POST /api/simulation/close-env"


@pytest.mark.asyncio
async def test_server_error_raises_unavailable(tmp_path, uploads):
    def handler(req):
        return httpx.Response(500, json={"success": False, "error": "boom"})
    j = MiroFishJudge(base_url="http://mirofish.test", data_dir=uploads, cache_path=tmp_path / "c.json",
                      poll_interval_s=0, transport=httpx.MockTransport(handler))
    with pytest.raises(MiroFishUnavailable):
        await j.evaluate([make_ad(0)], "UK", Brief())


@pytest.mark.asyncio
async def test_connection_error_raises_unavailable(tmp_path, uploads):
    def handler(req):
        raise httpx.ConnectError("refused", request=req)
    j = MiroFishJudge(base_url="http://mirofish.test", data_dir=uploads, cache_path=tmp_path / "c.json",
                      poll_interval_s=0, transport=httpx.MockTransport(handler))
    assert await j.available() is False
    with pytest.raises(MiroFishUnavailable):
        await j.evaluate([make_ad(0)], "UK", Brief())


def test_patch_rejects_too_many_ads():
    cfg = {"agent_configs": [{"agent_id": i} for i in range(3)]}
    with pytest.raises(MiroFishUnavailable):
        patch_simulation_config(cfg, [make_ad(i) for i in range(3)], 6)


def test_scoring_helpers():
    assert lexicon_sentiment([]) == 0.0
    assert lexicon_sentiment(["love it, amazing"]) == 1.0
    assert lexicon_sentiment(["boring, hate it"]) == -1.0
    s, f = score_from_metrics(0, 0, 0)
    assert s == 0.0 and 0.0 <= f <= 1.0
    s, f = score_from_metrics(1000, 1000, 1.0)
    assert s == 1.0 and f == 1.0
    _, f = score_from_metrics(0, 50, -1.0, dislikes=100)
    assert f == 0.0
