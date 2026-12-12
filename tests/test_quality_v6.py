"""v6 evolution-quality fixes: harsher selection, feed round (comparative judging), no idea bleed."""
from __future__ import annotations

import asyncio
import random

import pytest

from backend.models import Ad, AdStatus, BreederSettings, Brief, Genome


def _genome(i: int) -> Genome:
    return Genome(hook=f"hook {i}", angle=f"angle {i}", emotion="wry", format="meme", visual_motif=f"motif {i}",
                  claim=f"claim {i}", cta=f"cta {i}", audience_lens="engineers")


def _ad(i: int, f: float, island: str = "UK") -> Ad:
    return Ad(id=f"ad_{i:02d}", run_id="r", generation=0, island=island, genome=_genome(i), headline=f"Headline {i}",
              script="s", species_name="Latte test", fitness={"local_crowd": f})


# ------------------------------------------------------------------ selection
@pytest.mark.parametrize("p,kept", [(0.0, 6), (0.5, 4), (0.6, 4), (1.0, 3)])
def test_selection_keeps_about_four_of_ten_at_default(p, kept):
    from backend.operators import parents_kept, select

    s = BreederSettings(selection_pressure=p)
    assert BreederSettings().selection_pressure == 0.5 and BreederSettings().elite_count == 2
    ads = [_ad(i, i / 10) for i in range(10)]
    elites, parents, culled = select(ads, s, random.Random(3))
    assert len(elites) == 2
    assert len(elites) + len(parents) == kept == 2 + parents_kept(s)
    assert len(culled) == 10 - kept


def test_selection_default_pressure_three_islands_keeps_about_twelve():
    from backend.operators import select

    total = 0
    for isl in ("UK", "Japan", "US"):
        e, p, _ = select([_ad(i, random.Random(i).random(), isl) for i in range(10)], BreederSettings(), random.Random(1))
        total += len(e) + len(p)
    assert total == 12


def test_selection_rescued_always_kept_even_when_brutal():
    from backend.operators import select

    ads = [_ad(i, i / 10) for i in range(10)]
    ads[0].status = AdStatus.rescued
    ads[1].status = AdStatus.rescued
    e, p, c = select(ads, BreederSettings(selection_pressure=1.0), random.Random(0))
    ids = {a.id for a in p}
    assert {"ad_00", "ad_01"} <= ids


# ------------------------------------------------------------------ feed round
def test_rank_normalise_and_blend():
    from backend.judges.local_crowd import apply_feed, attention_of, rank_normalise
    from backend.models import Reaction

    assert rank_normalise({"a": 0.1, "b": 0.5, "c": 0.3}) == {"a": 0.0, "c": 0.5, "b": 1.0}
    assert rank_normalise({"a": 0.2, "b": 0.2}) == {"a": 0.5, "b": 0.5}
    picks = [{"twin_id": "t1", "stop": "b", "share": "b"}, {"twin_id": "t2", "stop": "b", "share": None},
             {"twin_id": "t3", "stop": "c", "share": None}, {"twin_id": "t4", "stop": "b", "share": "c"}]
    att = attention_of(picks, ["a", "b", "c"], 4)
    assert att["b"] == {"stops": 3, "shares": 1, "attention": round(3.5 / 4, 4)}
    assert att["a"]["attention"] == 0.0 and att["c"]["attention"] == round(1.5 / 4, 4)
    rs = [Reaction(ad_id=x, judge="j", judge_kind="local_crowd", score=0.5) for x in "abc"]
    out = {r.ad_id: r for r in apply_feed(rs, picks, 4)}
    assert out["b"].score == pytest.approx(0.4 * 0.5 + 0.6 * 1.0)
    assert out["c"].score == pytest.approx(0.4 * 0.5 + 0.6 * 0.5)
    assert out["a"].score == pytest.approx(0.4 * 0.5)
    m = out["b"].metrics
    assert m["rating"] == 0.5 and m["stops"] == 3 and m["shares"] == 1 and m["attention"] == round(3.5 / 4, 4)


def test_local_crowd_feed_round_blends_fitness(tmp_path):
    from backend.crowd import persona_of
    from backend.judges.local_crowd import LocalCrowd, attention_of, rank_normalise
    from backend.llm import MockLLM
    from backend.models import Twin

    llm = MockLLM()
    lc = LocalCrowd(llm, "run_x", tmp_path)
    twins = [Twin(id=f"twin_{i}", island="UK", name=f"P{i}", interests=["wry"], age_band="25-34")
             for i in range(20)]
    lc.set_crowd("UK", twins)
    ads = [_ad(i, 0.0) for i in range(6)]
    rounds, reacted = [], []

    async def on_round(island, picks, ad_ids, n):
        rounds.append((island, picks, ad_ids, n))

    async def on_twin(*a):
        reacted.append(a)

    rs = asyncio.run(lc.evaluate(ads, "UK", Brief(), on_twin=on_twin, on_feed_round=on_round))
    assert len(reacted) == 20 * 6  # every twin rated every ad (in batches of 10)
    assert len(rounds) == 1
    island, picks, ad_ids, n = rounds[0]
    assert island == "UK" and n == 20 and len(picks) == 20 and set(ad_ids) == {a.id for a in ads}
    assert all(set(p) == {"twin_id", "stop", "share"} and p["stop"] in ad_ids for p in picks)
    att = attention_of(picks, ad_ids, n)
    norm = rank_normalise({a: v["attention"] for a, v in att.items()})
    for r in rs:
        assert r.score == pytest.approx(0.4 * r.metrics["rating"] + 0.6 * norm[r.ad_id], abs=1e-3)
        assert r.metrics["stops"] == att[r.ad_id]["stops"]
    # calls: 6 ads x 2 rating batches + 4 feed batches of 5 twins
    assert llm.calls == 6 * 2 + 4


def test_feed_orders_are_shuffled_per_twin(tmp_path):
    from backend.judges.local_crowd import LocalCrowd
    from backend.llm import MockLLM

    seen = []

    class Spy(MockLLM):
        async def complete_json(self, task, system, user, schema, **kw):
            if task == "feed":
                seen.extend(t["feed_order"] for t in kw["context"]["twins"])
            return await super().complete_json(task, system, user, schema, **kw)

    lc = LocalCrowd(Spy(), "run_y", tmp_path)
    people = [{"twin_id": f"t{i}", "name": f"N{i}", "tastes": "wry"} for i in range(10)]
    picks, n = asyncio.run(lc.feed_round([_ad(i, 0) for i in range(8)], "UK", Brief(), people))
    assert n == 10 and len(seen) == 10 and len({tuple(o) for o in seen}) > 1
    assert all(sorted(o) == sorted(f"ad_{i:02d}" for i in range(8)) for o in seen)


# ------------------------------------------------------------------ idea bleed
def test_priors_do_not_leak_idea_specific_values_across_ideas(tmp_path):
    from backend.genebank.memory import MemoryGeneBank

    gb = MemoryGeneBank(tmp_path / "gb.json")
    gb.data["runs"] = {"r_db": {"idea": "TuringDB graph database"}, "r_fal": {"idea": "fal generative media"}}
    for rid, hook, n in (("r_db", "Don't trust our numbers. Rerun them.", 3), ("r_fal", "Ship pixels fast", 2)):
        for i in range(n):
            aid = f"{rid}_{i}"
            g = _genome(i).model_dump()
            g.update(hook=hook, emotion="wry" if rid == "r_db" else "playful")
            gb.data["ads"][gb._key(rid, aid)] = {"id": aid, "run_id": rid, "island": "UK", "generation": 0,
                                                 "genome": g, "fate": None, "headline": hook}
            gb._fate(rid, aid, "win")
    pri = asyncio.run(gb.priors("UK", idea="fal generative media"))
    hooks = {p["value"] for p in pri.get("hook", [])}
    assert hooks == {"Ship pixels fast"}
    # transferable keys still span ideas
    assert {p["value"] for p in pri["emotion"]} == {"wry", "playful"}
    # a brand-new idea gets NO idea-specific priors at all
    fresh = asyncio.run(gb.priors("UK", idea="a bakery in Leeds"))
    assert not any(k in fresh for k in ("hook", "angle", "claim", "cta", "visual_motif"))
    assert "emotion" in fresh and "format" in fresh
    # legacy call (no idea) is unchanged
    assert len(asyncio.run(gb.priors("UK"))["hook"]) == 2


def test_restrict_priors_without_idea_support_drops_idea_keys():
    from backend.genebank.base import restrict_priors

    pri = {"hook": [{"value": "x"}], "emotion": [{"value": "wry"}], "cta": [{"value": "y"}]}
    assert restrict_priors(pri, None) == {"emotion": [{"value": "wry"}]}


def test_headline_bleed_guard_mutates_hook():
    from backend.llm import MockLLM
    from backend.operators import fix_headline_bleed, norm_headline

    ad = _ad(1, 0.5)
    ad.headline = "Don't trust our numbers. Rerun them."
    old_hook = ad.genome.hook
    changed = asyncio.run(fix_headline_bleed(ad, Brief(product="fal", brand="fal"), MockLLM(),
                                             {norm_headline("don't  trust our numbers. RERUN them.")}))
    assert changed and ad.genome.hook != old_hook and "hook" in ad.mutated_genes
    assert norm_headline(ad.headline) != norm_headline("Don't trust our numbers. Rerun them.")
    # no match -> untouched
    assert not asyncio.run(fix_headline_bleed(ad, Brief(), MockLLM(), {"something else"}))
