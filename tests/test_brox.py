import asyncio
import csv
import io

import pytest

from backend.judges.brox import export_finalists, fetch_results_via_api, parse_import
from backend.models import SOURCE_LABELS, Ad, Brief, Finals, Genome, Run

HEADLINES = {"A": "Warmth you can hold", "B": "First frost, first sip", "C": "Your corner, your cup"}


@pytest.fixture
def run():
    r = Run(id="run_brox", brief=Brief())
    for i, (label, hl) in enumerate(HEADLINES.items()):
        ad = Ad(id=f"ad_{label.lower()}000001", run_id=r.id, generation=2, island=["UK", "Japan", "US"][i],
                genome=Genome(hook="h", angle="a", emotion="cosy", format="story",
                              visual_motif=f"visual {label}: steam over a cup", claim="oat milk",
                              cta="Visit today", audience_lens="commuters"),
                headline=hl, script=" ".join(["word"] * 80), species_name=f"Species {label}")
        r.ads[ad.id] = ad
    r.finals = Finals(finalist_ids=list(r.ads), labels={lbl: f"ad_{lbl.lower()}000001" for lbl in HEADLINES})
    return r


def by(reactions, ad_id, island):
    return [x for x in reactions if x.ad_id == ad_id and x.island == island]


def test_export_text(run):
    t = export_finalists(run, "text")
    for label, hl in HEADLINES.items():
        assert f"CONCEPT {label}" in t and hl in t and f"visual {label}" in t
    assert "G.B. nat. rep." in t and "Japan nat. rep." in t and "US nat. rep." in t
    assert "Decision Drivers" in t and "1-5" in t
    assert "word " * 61 not in t  # script truncated to 60 words
    for m in ("Appeal", "Believability", "Clarity", "Brand fit", "intent"):
        assert m in t


def test_export_csv(run):
    rows = list(csv.DictReader(io.StringIO(export_finalists(run, "csv"))))
    assert list(rows[0]) == ["label", "ad_id", "market", "headline", "script", "visual"]
    assert len(rows) == 9
    assert {r["label"] for r in rows} == {"A", "B", "C"}


def test_canonical_long_csv(run):
    text = '''concept_id,market,metric,value,scale,base,segment,note
A,US,appeal,3.42,1-5,200,all,
A,US,appeal_top2,48.5,pct,200,all,
ad_b000001,JP,intent,0.61,0-1,180,all,
B,JP,purchase intent,4,1-5,180,all,
A,GB,driver,,,200,all,"driver: price feels fair | share 31% | quote: ""feels like home"" | source line: ""I go there every morning"""
A,GB,brand fit,4.5,,200,all,
'''
    reactions, warnings = parse_import(text, run)
    a_us = by(reactions, "ad_a000001", "US")[0]
    assert a_us.metrics["appeal"] == pytest.approx((3.42 - 1) / 4, abs=1e-3)
    assert a_us.metrics["appeal_top2"] == pytest.approx(0.485)
    assert a_us.judge == SOURCE_LABELS["brox_manual"] and a_us.judge_kind == "brox" and a_us.simulated is False
    b_jp = by(reactions, "ad_b000001", "Japan")[0]
    assert b_jp.metrics["intent"] == pytest.approx(0.75)  # last wins: 4 on 1-5
    a_uk = by(reactions, "ad_a000001", "UK")[0]
    assert a_uk.quote == "I go there every morning"
    assert "real interview line" in a_uk.provenance and "feels like home" in a_uk.provenance
    assert any("inferred" in w for w in warnings)  # brand fit had no scale


def test_wide_csv(run):
    text = ("concept,market,base,appeal_mean,believability_mean,clarity_mean,brand_fit_mean,intent_mean,preferred_pct\n"
            "A,UK,200,4.2,3.9,4.5,4.0,3.6,41\n"
            "B,Japan,150,3.0,3.0,3.0,3.0,3.0,30\n"
            "C,US,210,5,5,5,5,5,29\n")
    reactions, _ = parse_import(text, run)
    assert len(reactions) == 3
    c = by(reactions, "ad_c000001", "US")[0]
    assert c.score == pytest.approx(1.0) and c.metrics["base"] == 210
    b = by(reactions, "ad_b000001", "Japan")[0]
    assert b.score == pytest.approx(0.5) and b.metrics["preferred"] == pytest.approx(0.30)


def test_markdown_table_and_drivers(run):
    text = """Here are the results:

| Concept | Market | Appeal (1-5) | Believability | Clarity | Brand fit | Purchase intent |
|---|---|---|---|---|---|---|
| A | UK | 4.1 | 3.8 | 4.4 | 4.0 | 3.5 |
| B | Japan | 72% | 65% | 80% | 70% | 55% |
| C | US | 6/7 | 5/7 | 6/7 | 5/7 | 4/7 |

[B | Japan] driver: seasonal and limited | share: 40% | quote: "It feels special, only in winter" | source line: "I always buy the winter limited drinks"
"""
    reactions, warnings = parse_import(text, run)
    assert len(reactions) == 3
    a = by(reactions, "ad_a000001", "UK")[0]
    assert a.metrics["appeal"] == pytest.approx((4.1 - 1) / 4)
    b = by(reactions, "ad_b000001", "Japan")[0]
    assert b.metrics["clarity"] == pytest.approx(0.8)
    assert b.quote == "I always buy the winter limited drinks" and "real interview line" in b.provenance
    c = by(reactions, "ad_c000001", "US")[0]
    assert c.metrics["appeal"] == pytest.approx(5 / 6, abs=1e-3)


def test_free_text_paste(run):
    text = """Ask Brox summary
Concept A — G.B. nat. rep. (n=200)
- Appeal 4.2/5, believability 3.9/5, clarity 4.5 out of 5, brand fit 4.0/5, purchase intent 3.6/5
- Driver: cosy and local | share: 31%
  "It looks like my local, I'd pop in."
  *Predicted from this line in the interview:* "I like places where they know my order."
B (Japan): appeal 68%, intent 55%
C: appeal 8.1/10, intent 7/10 (US)
Concept C — US: clarity 4.8
"""
    reactions, warnings = parse_import(text, run)
    a = by(reactions, "ad_a000001", "UK")[0]
    assert a.metrics["appeal"] == pytest.approx(0.8)
    assert a.metrics["brand_fit"] == pytest.approx(0.75)
    assert a.metrics["intent"] == pytest.approx(0.65)
    assert a.metrics["base"] == 200
    assert a.quote == "I like places where they know my order."
    assert "real interview line" in a.provenance
    b = by(reactions, "ad_b000001", "Japan")[0]
    assert b.metrics["appeal"] == pytest.approx(0.68)
    c = by(reactions, "ad_c000001", "US")[0]
    assert c.metrics["appeal"] == pytest.approx(0.81)
    assert c.metrics["clarity"] == pytest.approx(0.95)
    assert all(r.simulated is False and r.judge_kind == "brox" for r in reactions)


def test_predicted_quote_only(run):
    text = 'A (US): appeal 4/5\n[A | US] driver: warmth | share: 20% | quote: "Looks cosy"\n'
    reactions, _ = parse_import(text, run)
    r = reactions[0]
    assert r.quote == "Looks cosy" and "predicted twin answer" in r.provenance


@pytest.mark.parametrize("garbage", [
    "", "   ", "hello world", "!!!\x00\x01|||,,,", "1,2,3\n4,5,6", "| a | b |\n|---|---|\n| x | y |",
    "concept,market,metric,value\nZ,US,appeal,abc\n", "A: appeal banana", "‮" * 50, "9" * 5000,
    "source,question,option,count,pct,base\ntabulation,q3,1 (not at all likely),197,98.5,200\n",
])
def test_garbage_never_raises(run, garbage):
    reactions, warnings = parse_import(garbage, run)
    assert isinstance(reactions, list) and isinstance(warnings, list)
    assert reactions == [] and warnings


def test_no_finalists():
    reactions, warnings = parse_import("A: appeal 4/5", Run(brief=Brief()))
    assert reactions == [] and warnings


def test_api_stub(monkeypatch, run):
    monkeypatch.setenv("BROX_API_URL", "https://example.invalid")
    monkeypatch.setenv("BROX_API_KEY", "x")
    with pytest.raises(NotImplementedError):
        asyncio.run(fetch_results_via_api(run))
    monkeypatch.delenv("BROX_API_URL")
    with pytest.raises(RuntimeError):
        asyncio.run(fetch_results_via_api(run))


def test_test_fixture_paste_is_flagged_simulated(run):
    text = ("# TEST FIXTURE - hand-written, not real brox output\n"
            "concept,market,base,appeal_mean,believability_mean,clarity_mean,brand_fit_mean,intent_mean,preferred_pct\n"
            "A,UK,200,4.2,3.9,4.5,4.0,3.6,41\n")
    reactions, warnings = parse_import(text, run)
    assert reactions
    assert all(r.simulated and r.provenance.startswith("TEST FIXTURE") for r in reactions)
    assert any("TEST FIXTURE" in w for w in warnings)
