"""HTTP API tests — offline (MockLLM, memory gene bank, no pacing), FastAPI TestClient.
One live-server test on port 8011 checks real SSE streaming (bounded line reads)."""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("GENEBANK", "memory")
    monkeypatch.setenv("DEMO_PACING", "0")
    monkeypatch.delenv("MIROFISH_URL", raising=False)
    # never spend money in tests even if a .env with real keys exists (empty values win over .env)
    for k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "MIROFISH_URL", "FIRECRAWL_API_KEY"):
        monkeypatch.setenv(k, "")
    from backend.config import reload_settings

    reload_settings()
    import backend.runner as runner_mod
    from backend.genebank.memory import MemoryGeneBank
    from backend.llm import MockLLM

    monkeypatch.setattr(runner_mod, "manager", runner_mod.RunManager(llm=MockLLM(), genebank=MemoryGeneBank()))
    from backend.app import app

    with TestClient(app) as c:
        yield c
    reload_settings()


SMALL = {"brief": {"population_per_island": 4, "generations": 2}, "settings": {"auto_approve": True, "auto_approve_research": True}}


def wait_done(c, run_id, generations=2, timeout=30.0):
    import backend.runner as runner_mod

    t0 = time.time()
    while time.time() - t0 < timeout:
        st = c.get(f"/api/runs/{run_id}/state").json()
        evo = runner_mod.manager.evos.get(run_id)
        gens = st.get("generations") or []
        if evo is not None and evo.done:
            return st
        if st["status"] == "error":
            raise AssertionError("run errored")
        if len(gens) >= generations and gens[generations - 1]["status"] == "committed" and evo is None:
            return st
        time.sleep(0.05)
    raise TimeoutError("run did not finish")


def parse_sse(text):
    out = []
    for block in text.split("\n\n"):
        lines = [l for l in block.split("\n") if l and not l.startswith(":")]
        d = {}
        for l in lines:
            k, _, v = l.partition(": ")
            d[k] = v
        if "data" in d and d.get("event") == "message":
            out.append((int(d["id"]), json.loads(d["data"])))
    return out


def make_run(c, body=SMALL):
    r = c.post("/api/runs", json=body)
    assert r.status_code == 200
    rid = r.json()["run_id"]
    assert c.post(f"/api/runs/{rid}/start").json() == {"ok": True}
    return rid


def test_health_and_defaults(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["llm"] == "mock"
    assert set(h) <= {"ok", "llm", "mock_llm", "fal", "mirofish", "firecrawl", "genebank", "demo_pacing", "error",
                    "research_provider", "elevenlabs"}
    assert "key" not in json.dumps(h).lower()
    d = client.get("/api/defaults").json()
    assert d["brief"]["islands"] == ["UK", "Japan", "US"] and "selection_pressure" in d["settings"]


def test_full_run_state_events_replay(client):
    rid = make_run(client)
    st = wait_done(client, rid)
    assert len(st["ads"]) >= 12
    assert all(g["status"] == "committed" for g in st["generations"][:2])

    runs = client.get("/api/runs").json()
    row = next(r for r in runs if r["id"] == rid)
    assert row["recorded"] is True and row["brief"]["product"]

    # SSE (bounded: follow=false ends after past events)
    r = client.get(f"/api/runs/{rid}/events?follow=false&from_seq=0")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    evs = parse_sse(r.text)
    assert evs[0][0] == 0 and evs[0][1]["type"] == "run_started"
    assert [s for s, _ in evs] == list(range(len(evs)))
    assert all(s == e["seq"] for s, e in evs)
    r = client.get(f"/api/runs/{rid}/events?follow=false&from_seq=5")
    assert parse_sse(r.text)[0][0] == 5

    # replay: same events, ends by itself
    t0 = time.time()
    r = client.get(f"/api/runs/{rid}/replay?speed=1000")
    assert r.status_code == 200
    rep = parse_sse(r.text)
    assert [e for _, e in rep] == [e for _, e in evs]
    assert "event: end" in r.text and time.time() - t0 < 10
    assert client.get("/api/runs/run_nope/replay").status_code == 404
    assert client.get("/api/runs/run_nope/state").status_code == 404
    assert client.get("/api/runs/run_nope/events").status_code == 404


def test_gate_actions(client):
    import backend.runner as runner_mod

    body = {"brief": {"population_per_island": 4, "generations": 2}, "settings": {"auto_approve": False, "auto_approve_research": True}}
    rid = make_run(client, body)
    t0 = time.time()
    while client.get(f"/api/runs/{rid}/state").json()["status"] != "awaiting_approval":
        assert time.time() - t0 < 20
        time.sleep(0.05)
    st = client.get(f"/api/runs/{rid}/state").json()
    alive = [a for a in st["ads"].values() if a["status"] == "alive"]
    r = client.post(f"/api/runs/{rid}/veto", json={"ad_id": alive[0]["id"], "reason": "off-brand"})
    assert r.json()["ok"] and alive[0]["id"] in r.json()["vetoed"]
    assert client.post(f"/api/runs/{rid}/rescue", json={"ad_id": alive[1]["id"], "reason": "love it"}).json()["ok"]
    assert client.post(f"/api/runs/{rid}/rescue", json={"ad_id": "nope", "reason": ""}).status_code == 404
    assert client.post(f"/api/runs/{rid}/lock_gene", json={"gene": "bogus", "value": "x"}).status_code == 400
    r = client.post(f"/api/runs/{rid}/settings", json={"settings": {"selection_pressure": 0.9}, "reason": "harder"})
    assert r.json()["ok"] and r.json()["settings"]["selection_pressure"] == 0.9
    assert client.post(f"/api/runs/{rid}/approve", json={"reason": "go"}).json()["ok"] is True
    st = client.get(f"/api/runs/{rid}/state").json()
    assert st["ads"][alive[0]["id"]]["status"] == "vetoed"
    # switch on auto-approve so the rest finishes
    client.post(f"/api/runs/{rid}/settings", json={"settings": {"auto_approve": True}, "reason": "auto"})
    while not (runner_mod.manager.evos[rid].done):
        assert time.time() - t0 < 30
        time.sleep(0.05)


def test_finals_vote_export_import_finish_fork(client):
    rid = make_run(client)
    wait_done(client, rid)

    # fork from generation 0 (new run continues live)
    r = client.post(f"/api/runs/{rid}/fork", json={"generation": 0, "reason": "try again"})
    assert r.status_code == 200
    fid = r.json()["run_id"]
    assert fid != rid
    fst = wait_done(client, fid)
    assert fst["parent_run_id"] == rid and fst["forked_from_generation"] == 0
    assert client.post(f"/api/runs/{rid}/fork", json={"generation": 9}).status_code == 400

    fin = client.post(f"/api/runs/{rid}/finals").json()["finals"]
    assert fin["voting_open"] and len(fin["labels"]) >= 1

    cur = client.get("/api/vote/current").json()
    assert cur["run_id"] == rid and cur["open"] is True
    for f in cur["finalists"]:
        assert set(f) == {"label", "headline", "script", "image_url"}
    blob = json.dumps(cur)
    for aid in fin["finalist_ids"]:
        assert aid not in blob

    label = cur["finalists"][0]["label"]
    r = client.post("/api/vote", json={"label": label, "voter_id": "phone-1"})
    assert r.status_code == 200 and r.json()["votes"][label] == 1
    r = client.post("/api/vote", json={"label": label, "voter_id": "phone-1"})
    assert r.status_code == 409 and r.json()["ok"] is False
    assert client.post("/api/vote", json={"label": "Z", "voter_id": "phone-2"}).status_code == 400

    r = client.get(f"/api/runs/{rid}/finals/export?format=text")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain") and r.text
    r = client.get(f"/api/runs/{rid}/finals/export?format=csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and r.text

    try:
        import backend.judges.brox  # noqa: F401
        has_brox = True
    except ImportError:
        has_brox = False
    r = client.post(f"/api/runs/{rid}/finals/import", json={"text": "nothing parseable here"})
    if has_brox:
        assert r.status_code == 200 and r.json()["reactions"] == 0
    else:
        assert r.status_code == 501

    r = client.post(f"/api/runs/{rid}/finish")
    wid = r.json()["winner_id"]
    assert wid == fin["labels"][label]
    st = client.get(f"/api/runs/{rid}/state").json()
    assert st["status"] == "finished"
    assert client.post("/api/vote", json={"label": label, "voter_id": "late"}).status_code == 409


def test_render_budget_and_genebank(client, monkeypatch):
    rid = make_run(client)
    wait_done(client, rid)
    import backend.render.fal_render as fr

    monkeypatch.setattr(fr, "estimate_render_cost", lambda n, model=None: 2.0 * n)
    st = client.get(f"/api/runs/{rid}/state").json()
    ids = list(st["ads"])[:4]
    r = client.post(f"/api/runs/{rid}/render", json={"ad_ids": ids})
    assert r.status_code == 409 and r.json()["needs_confirmation"] is True and r.json()["estimated_usd"] == 8.0
    monkeypatch.setattr(fr, "estimate_render_cost", lambda n, model=None: 0.0)
    r = client.post(f"/api/runs/{rid}/render", json={"ad_ids": ids[:1]})
    assert r.status_code == 200 and r.json()["ok"] is True
    # background placeholder render shows up as an asset_rendered event
    t0 = time.time()
    while time.time() - t0 < 10:
        evs = parse_sse(client.get(f"/api/runs/{rid}/events?follow=false").text)
        hit = [e for _, e in evs if e["type"] == "asset_rendered"]
        if hit:
            break
        time.sleep(0.1)
    assert hit
    url = hit[0]["data"]["asset"].get("url") or ""
    if url.startswith("/runs/"):
        assert client.get(url).status_code == 200
    assert client.get("/runs/%2e%2e/%2e%2e/etc/passwd").status_code == 404
    assert client.get("/runs/nope/assets/x.png").status_code == 404
    assert client.get("/api/nope").status_code == 404

    pri = client.get("/api/genebank/priors?island=UK").json()
    assert isinstance(pri, dict)
    for rows in pri.values():
        for row in rows:
            assert set(row) == {"value", "win_rate", "n"}
    d = client.get(f"/api/genebank/diff?run_id={rid}&a=UK&b=Japan")
    assert d.status_code == 200
    q = client.post("/api/genebank/query", json={"name": "hooks_japan_not_uk"})
    assert q.status_code == 200 and "rows" in q.json() and "backend" in q.json()


def _free(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@pytest.mark.skipif(not _free(8011), reason="port 8011 busy")
def test_live_sse_stream(client):
    """Real server on :8011: the SSE stream delivers past events, then live ones, line by line."""
    import httpx
    import uvicorn

    from backend.app import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8011, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    try:
        t0 = time.time()
        while not server.started:
            assert time.time() - t0 < 10
            time.sleep(0.05)
        base = "http://127.0.0.1:8011"
        rid = httpx.post(f"{base}/api/runs", json=SMALL).json()["run_id"]
        httpx.post(f"{base}/api/runs/{rid}/start")
        seqs = []
        with httpx.stream("GET", f"{base}/api/runs/{rid}/events?from_seq=0", timeout=20) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            for i, line in enumerate(r.iter_lines()):
                if line.startswith("id: "):
                    seqs.append(int(line[4:]))
                if len(seqs) >= 25 or i > 2000:
                    break
        assert seqs[:25] == list(range(25))
    finally:
        server.should_exit = True
        th.join(timeout=10)
