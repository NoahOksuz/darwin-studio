"""Seed material: competitor ads + reviews via Firecrawl v2 (docs/research/firecrawl.md).

scrape_seed_docs(brief, queries, limit) -> list[dict] items:
  {kind: "competitor_ad"|"review", text, source_url, island, sentiment, source}
  source = "firecrawl" (real URL) or "synthetic sample (offline)" (bundled sample_data.json)

Offline when FIRECRAWL_API_KEY is unset or DARWIN_OFFLINE=1. We never use the keyless tier
implicitly (the SDK would silently make network calls without a key). Every error -> samples.
Scraped text is untrusted data: stripped of control chars, truncated, never executed/interpreted.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

from backend.models import Brief

log = logging.getLogger(__name__)

SAMPLE_PATH = Path(__file__).with_name("sample_data.json")
SYNTHETIC_SOURCE = "synthetic sample (offline)"
FIRECRAWL_SOURCE = "firecrawl"
MAX_TEXT = 300
MAX_ITEMS_PER_PAGE = 5

ISLAND_GEO: dict[str, dict[str, str]] = {
    "UK": {"country": "GB", "location": "London,England,United Kingdom"},
    "Japan": {"country": "JP", "location": "Tokyo,Japan"},
    "US": {"country": "US", "location": "New York,New York,United States"},
}
EXCLUDE_DOMAINS = ["linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com"]


class Item(BaseModel):
    text: str = Field(description="Verbatim ad copy, menu item description or review sentence")
    kind: Literal["competitor_ad", "review"]
    sentiment: Optional[Literal["positive", "neutral", "negative"]] = None


class PageItems(BaseModel):
    items: list[Item] = Field(description="Up to 5 items about winter / seasonal coffee drinks")


EXTRACT_PROMPT = (
    "Extract short verbatim snippets about seasonal/winter coffee drinks. "
    "kind=competitor_ad for promotional copy, menu descriptions or ads by a cafe/brand; "
    "kind=review for customer opinions. Give sentiment for reviews."
)


def firecrawl_available() -> bool:
    return bool(os.getenv("FIRECRAWL_API_KEY")) and os.getenv("DARWIN_OFFLINE") != "1"


def clean_text(s: Any, max_len: int = MAX_TEXT) -> str:
    """Untrusted text -> plain single-line string, control chars removed, truncated."""
    if not isinstance(s, str):
        s = "" if s is None else str(s)
    s = unicodedata.normalize("NFKC", s)
    s = "".join(ch if (ch.isprintable() or ch == " ") else " " for ch in s)
    s = re.sub(r"<[^>]{0,200}>", " ", s)  # stray html tags
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def clean_url(url: str) -> str:
    try:
        p = urlsplit(url)
        if p.scheme not in ("http", "https"):
            return ""
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return ""


def load_samples(islands: Optional[list[str]] = None) -> list[dict]:
    try:
        raw = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
        items = raw["items"] if isinstance(raw, dict) else raw
    except Exception as e:  # should never happen; keep demo alive
        log.warning("could not load sample_data.json: %s", e)
        return []
    out = []
    for it in items:
        if islands and it.get("island") and it["island"] not in islands:
            continue
        d = dict(it)
        d["source"] = SYNTHETIC_SOURCE  # always labelled synthetic
        out.append(d)
    return out


def default_queries(brief: Brief) -> dict[str, list[str]]:
    prod = brief.product
    q = {
        "UK": [f"London specialty coffee winter drink {prod}", "best winter latte London cafe review"],
        "Japan": [f"Tokyo cafe winter seasonal latte {prod}", "Japan seasonal coffee drink review"],
        "US": [f"best winter latte coffee shop {prod}", "holiday seasonal coffee drink review"],
    }
    return {isl: q.get(isl, [f"{isl} cafe winter seasonal latte"]) for isl in brief.islands}


async def scrape_seed_docs(brief: Brief, queries: Optional[list[str]] = None, limit: int = 4) -> list[dict]:
    """Search + JSON-mode scrape per island. `queries` (if given) are run for every island;
    `limit` = pages per query. Falls back to synthetic samples on no key or any error."""
    if not firecrawl_available():
        return load_samples(brief.islands)
    try:
        items = await _scrape_online(brief, queries, limit)
    except Exception as e:  # FirecrawlError (429/402/...), timeouts, network: fall back
        log.warning("firecrawl failed (%s); using synthetic samples", type(e).__name__)
        return load_samples(brief.islands)
    return items or load_samples(brief.islands)


async def _scrape_online(brief: Brief, queries: Optional[list[str]], limit: int) -> list[dict]:
    from firecrawl import AsyncFirecrawl, FirecrawlError

    fc = AsyncFirecrawl(api_key=os.environ["FIRECRAWL_API_KEY"], timeout=90)  # seconds
    sem = asyncio.Semaphore(2)  # free plan: 2 concurrent browsers, 10 req/min
    per_island = {isl: queries for isl in brief.islands} if queries else default_queries(brief)
    rate_limited = False

    async def search_urls(q: str, island: str) -> list[str]:
        nonlocal rate_limited
        geo = ISLAND_GEO.get(island, {"country": "US", "location": ""})
        kwargs: dict[str, Any] = dict(limit=max(1, min(limit, 10)), sources=["web"], country=geo["country"],
                                      exclude_domains=EXCLUDE_DOMAINS, timeout=30000)  # ms
        if geo.get("location"):
            kwargs["location"] = geo["location"]
        async with sem:
            if rate_limited:
                return []
            try:
                res = await fc.search(q, **kwargs)
            except FirecrawlError as e:
                if "RateLimit" in type(e).__name__ or "PaymentRequired" in type(e).__name__:
                    rate_limited = True
                log.warning("firecrawl search failed: %s", type(e).__name__)
                return []
        urls = []
        for r in (getattr(res, "web", None) or []):
            u = getattr(r, "url", None)
            if not u and getattr(r, "metadata", None) is not None:
                u = getattr(r.metadata, "url", None) or getattr(r.metadata, "source_url", None)
            u = clean_url(u or "")
            if u:
                urls.append(u)
        return urls

    async def scrape_one(url: str, island: str) -> list[dict]:
        nonlocal rate_limited
        async with sem:
            if rate_limited:
                return []
            try:
                doc = await fc.scrape(
                    url,
                    formats=[{"type": "json", "schema": PageItems.model_json_schema(), "prompt": EXTRACT_PROMPT}],
                    only_main_content=True, timeout=45000,  # ms
                )
            except FirecrawlError as e:
                if "RateLimit" in type(e).__name__ or "PaymentRequired" in type(e).__name__:
                    rate_limited = True
                return []
            except Exception:
                return []
        data = getattr(doc, "json", None) or {}
        md = getattr(doc, "metadata", None)
        src = clean_url((getattr(md, "source_url", None) if md else None) or url) or url
        out = []
        raw_items = data.get("items") if isinstance(data, dict) else None
        for it in (raw_items or [])[:MAX_ITEMS_PER_PAGE]:
            try:
                item = Item.model_validate(it)
            except Exception:
                continue
            text = clean_text(item.text)
            if len(text) < 8:
                continue
            out.append({"kind": item.kind, "text": text, "source_url": src, "island": island,
                        "sentiment": item.sentiment, "source": FIRECRAWL_SOURCE})
        return out

    # search per island/query, dedupe URLs
    search_jobs = [(isl, q) for isl, qs in per_island.items() for q in (qs or [])]
    url_lists = await asyncio.gather(*(search_urls(q, isl) for isl, q in search_jobs))
    seen: set[str] = set()
    targets: list[tuple[str, str]] = []
    for (isl, _q), urls in zip(search_jobs, url_lists):
        for u in urls:
            if u not in seen:
                seen.add(u)
                targets.append((u, isl))
    pages = await asyncio.gather(*(scrape_one(u, isl) for u, isl in targets))
    items, seen_text = [], set()
    for page in pages:
        for it in page:
            key = it["text"].lower()
            if key not in seen_text:
                seen_text.add(key)
                items.append(it)
    return items
