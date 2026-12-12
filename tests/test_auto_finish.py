"""settings.auto_finish: a hands-free run goes research -> generations -> finals -> finished, then the winner chain."""
import asyncio

import pytest

from backend.models import BreederSettings, Brief
from tests.test_core import env, make_manager  # noqa: F401  (env is a fixture)


@pytest.mark.asyncio
async def test_auto_finish_runs_whole_workflow(env, monkeypatch):
    monkeypatch.setenv("WINNER_VIDEO", "0")  # no video chain in tests
    m = make_manager()
    run = await m.create_run(Brief(generations=2, population_per_island=4, islands=["UK", "US"]),
                             BreederSettings(auto_approve=True, auto_approve_research=True, auto_finish=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=120)
    for _ in range(100):
        if run.status == "finished":
            break
        await asyncio.sleep(0.05)
    types = [e.type for e in m.logs[run.id].events]
    assert run.status == "finished", run.status
    assert "finals_started" in types or any(t.startswith("finals") for t in types)
    assert "run_finished" in types


@pytest.mark.asyncio
async def test_without_auto_finish_waits_for_human(env):
    m = make_manager()
    run = await m.create_run(Brief(generations=1, population_per_island=4, islands=["UK", "US"]),
                             BreederSettings(auto_approve=True, auto_approve_research=True))
    await m.start(run.id)
    await m.wait(run.id, timeout=120)
    await asyncio.sleep(0.2)
    assert run.status != "finished"
