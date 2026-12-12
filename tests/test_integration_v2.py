"""v2 integration checks: mock runs never spend Firecrawl credits; predators see the research an ad cites."""
from __future__ import annotations

import asyncio
import json

from backend import research
from backend.llm import MockLLM
from backend.models import Ad, Brief, Finding, Genome, ResearchDossier, Source
from backend.predators import ad_evidence, screen


class RealishLLM(MockLLM):
    is_mock = False

    async def web_search(self, *a, **k):  # pragma: no cover - never called here
        return []


def test_auto_never_picks_firecrawl_with_mock_llm(monkeypatch):
    monkeypatch.setattr(research, "firecrawl_key_present", lambda: True)
    assert research.provider_chain("auto", MockLLM()) == ["synthetic"]
    assert research.provider_chain("auto", RealishLLM())[0] == "firecrawl"
    # an explicit choice still tries Firecrawl (covered by the fake-client tests)
    assert research.provider_chain("firecrawl", MockLLM())[0] == "firecrawl"


def _dossier() -> ResearchDossier:
    src = Source(id="src_1", url="https://example.org/a", title="t", provider="claude_web_search", island="UK")
    return ResearchDossier(idea="x", provider="claude_web_search", sources=[src], findings=[
        Finding(id="fnd_s", island="UK", category="demographics", text="Most flats lack bike storage.",
                source_ids=["src_1"], provider="claude_web_search", confidence=0.8),
        Finding(id="fnd_u", island="UK", category="culture", text="Brits like dry humour.",
                source_ids=[], provider="model_knowledge", confidence=0.4),
        Finding(id="fnd_d", island="UK", category="seasonal", text="dropped one", source_ids=["src_1"],
                provider="claude_web_search", confidence=0.5, dropped=True),
    ])


def _ad(inspired: list[str]) -> Ad:
    g = Genome(hook="h", angle="a", emotion="e", format="f", visual_motif="v", claim="c", cta="t", audience_lens="x")
    return Ad(run_id="r", generation=0, island="UK", genome=g, headline="H", script="S", species_name="S s",
              inspired_by=inspired)


def test_ad_evidence_labels_and_skips_dropped():
    ev = ad_evidence(_ad(["fnd_s", "fnd_u", "fnd_d", "fnd_missing"]), _dossier())
    assert ev == ["[SOURCED] Most flats lack bike storage.", "[UNSOURCED] Brits like dry humour."]
    assert ad_evidence(_ad([]), _dossier()) == [] and ad_evidence(_ad(["fnd_s"]), None) == []


def test_predators_receive_cited_evidence():
    seen: list[dict] = []

    class Spy(MockLLM):
        async def complete_json(self, task, system, user, schema, **kw):
            if task.startswith("predator"):
                seen.append({"task": task, "user": json.loads(user)})
            return await super().complete_json(task, system, user, schema, **kw)

    ad = _ad(["fnd_s"])
    asyncio.run(screen([ad], Brief(), Spy(), research=_dossier()))
    assert {s["task"] for s in seen} == {"predator_brand", "predator_truth"}
    for s in seen:
        row = s["user"]["ads"][0]
        key = next(k for k in row if k.startswith("evidence"))
        assert row[key] == ["[SOURCED] Most flats lack bike storage."]
