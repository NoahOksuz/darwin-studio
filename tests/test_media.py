import asyncio
import json

import pytest

from backend.models import Ad, Brief, Genome
from backend.render import fal_render
from backend.render.fal_render import (
    FalBudgetExceeded, estimate_render_cost, render_key_image, render_placeholder_svg,
)
from backend.seed import firecrawl_seed
from backend.seed.firecrawl_seed import SYNTHETIC_SOURCE, clean_text, scrape_seed_docs


def _ad(ad_id="ad_test01", island="Japan"):
    return Ad(
        id=ad_id, run_id="run_t", generation=1, island=island,
        genome=Genome(hook="First frost", angle="warmth", emotion="nostalgic", format="story",
                      visual_motif="steam rising from a cup on a snowy windowsill <b>&",
                      claim="made with oat milk", cta="Find us on Elm St", audience_lens="commuters"),
        headline="Warmth you can hold & share", script="A short script.", species_name="Latte frostia",
    )


@pytest.fixture
def no_keys(monkeypatch):
    for k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "FIRECRAWL_API_KEY", "FAL_BUDGET_USD"):
        monkeypatch.delenv(k, raising=False)


def test_placeholder_offline(tmp_path, no_keys):
    run_dir = tmp_path / "run_t"
    asset = asyncio.run(render_key_image(_ad(), Brief(), run_dir))
    f = run_dir / "assets" / "ad_test01.svg"
    assert f.exists()
    svg = f.read_text()
    assert svg.startswith("<svg") and "placeholder — no render" in svg and "Latte frostia" in svg
    assert "&lt;b&gt;" in svg  # escaped
    assert asset.cost_usd == 0 and asset.model == "placeholder"
    assert asset.url == "/runs/run_t/assets/ad_test01.svg"
    assert not (tmp_path / "fal_spend.json").exists()


def test_estimate():
    assert estimate_render_cost(10, "fal-ai/gemini-25-flash-image") == pytest.approx(0.398)
    assert estimate_render_cost(0) == 0
    assert estimate_render_cost(2, "unknown/model") == pytest.approx(0.08)


class _FakeFal:
    def __init__(self):
        self.calls = []

    async def subscribe_async(self, model, arguments, headers=None, client_timeout=None):
        assert client_timeout
        self.calls.append((model, arguments))
        return {"images": [{"url": "https://v3.fal.media/files/x/out.png", "content_type": "image/png"}]}


@pytest.fixture
def fake_fal(monkeypatch, tmp_path):
    import sys
    fake = _FakeFal()
    monkeypatch.setitem(sys.modules, "fal_client", fake)
    monkeypatch.setenv("FAL_KEY", "test-not-a-real-key")

    async def fake_download(url, dest):
        dest.write_bytes(b"\x89PNG fake")
    monkeypatch.setattr(fal_render, "_download", fake_download)
    return fake


def test_fal_render_cache_and_ledger(tmp_path, fake_fal, monkeypatch):
    monkeypatch.setenv("FAL_BUDGET_USD", "1")
    run_dir = tmp_path / "run_t"
    brief = Brief(product_image_url="https://example.com/cup.png")
    a1 = asyncio.run(render_key_image(_ad(), brief, run_dir))
    assert a1.model == "fal-ai/gemini-25-flash-image/edit"
    assert fake_fal.calls[0][1]["image_urls"] == ["https://example.com/cup.png"]
    assert fake_fal.calls[0][1]["aspect_ratio"] == "16:9"
    assert a1.url == "/runs/run_t/assets/ad_test01.png" and a1.cost_usd > 0
    assert a1.source_url.startswith("https://")
    spent = json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"]
    assert spent == pytest.approx(0.0398)
    # cache hit: no new call, no new spend
    a2 = asyncio.run(render_key_image(_ad(), brief, run_dir))
    assert len(fake_fal.calls) == 1 and a2.cost_usd == 0 and a2.url == a1.url
    assert json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"] == pytest.approx(0.0398)


def test_budget_guard(tmp_path, fake_fal, monkeypatch):
    monkeypatch.setenv("FAL_BUDGET_USD", "0.05")
    monkeypatch.setenv("FAL_IMAGE_MODEL", "fal-ai/gemini-25-flash-image")  # $0.04/image
    (tmp_path / "fal_spend.json").write_text(json.dumps({"total_usd": 0.03, "items": []}))
    with pytest.raises(FalBudgetExceeded):
        asyncio.run(render_key_image(_ad("ad_b"), Brief(), tmp_path / "run_t"))
    assert fake_fal.calls == []


def test_fal_error_falls_back(tmp_path, fake_fal, monkeypatch):
    async def boom(*a, **k):
        raise TimeoutError("slow")
    fake_fal.subscribe_async = boom
    asset = asyncio.run(render_key_image(_ad("ad_e"), Brief(), tmp_path / "run_t"))
    assert asset.model.startswith("placeholder") and asset.cost_usd == 0
    assert json.loads((tmp_path / "fal_spend.json").read_text())["total_usd"] == pytest.approx(0)


def test_placeholder_svg_unknown_island():
    assert "<svg" in render_placeholder_svg(_ad(island="Mars"), Brief())


# ----------------------------- firecrawl ----------------------------------- #


def test_firecrawl_offline_samples(no_keys):
    docs = asyncio.run(scrape_seed_docs(Brief(), None, 3))
    assert len(docs) >= 30
    assert all(d["source"] == SYNTHETIC_SOURCE for d in docs)
    assert {d["island"] for d in docs} == {"UK", "Japan", "US"}
    assert {d["kind"] for d in docs} == {"competitor_ad", "review"}
    only_uk = asyncio.run(scrape_seed_docs(Brief(islands=["UK"]), None, 3))
    assert only_uk and all(d["island"] == "UK" for d in only_uk)


def test_firecrawl_error_falls_back(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-not-real")
    monkeypatch.delenv("DARWIN_OFFLINE", raising=False)

    async def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(firecrawl_seed, "_scrape_online", boom)
    docs = asyncio.run(scrape_seed_docs(Brief(), ["q"], 2))
    assert docs and all(d["source"] == SYNTHETIC_SOURCE for d in docs)


def test_clean_text():
    s = clean_text("  Hello\x00 <script>x</script>\n world " + "a" * 500)
    assert "\x00" not in s and "<script>" not in s and len(s) <= 300
