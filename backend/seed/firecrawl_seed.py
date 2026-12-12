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

# Research geo per island (research agent): Firecrawl country/location + Claude web-search user_location.
# city/region/timezone feed Claude's `user_location`; language is a hint for localised queries.
GEO: dict[str, dict[str, str]] = {
    "UK": {"country": "GB", "location": "London,England,United Kingdom", "city": "London", "region": "England",
           "timezone": "Europe/London", "language": "en"},
    "Japan": {"country": "JP", "location": "Tokyo,Japan", "city": "Tokyo", "region": "Tokyo",
              "timezone": "Asia/Tokyo", "language": "ja"},
    "US": {"country": "US", "location": "New York,New York,United States", "city": "New York", "region": "New York",
           "timezone": "America/New_York", "language": "en"},
    "France": {"country": "FR", "location": "Paris,Ile-de-France,France", "city": "Paris", "timezone": "Europe/Paris", "language": "fr"},
    "Germany": {"country": "DE", "location": "Berlin,Germany", "city": "Berlin", "timezone": "Europe/Berlin", "language": "de"},
    "Italy": {"country": "IT", "location": "Milan,Lombardy,Italy", "city": "Milan", "timezone": "Europe/Rome", "language": "it"},
    "Spain": {"country": "ES", "location": "Madrid,Spain", "city": "Madrid", "timezone": "Europe/Madrid", "language": "es"},
    "Netherlands": {"country": "NL", "location": "Amsterdam,Netherlands", "city": "Amsterdam", "timezone": "Europe/Amsterdam", "language": "nl"},
    "Ireland": {"country": "IE", "location": "Dublin,Ireland", "city": "Dublin", "timezone": "Europe/Dublin", "language": "en"},
    "Sweden": {"country": "SE", "location": "Stockholm,Sweden", "city": "Stockholm", "timezone": "Europe/Stockholm", "language": "sv"},
    "Australia": {"country": "AU", "location": "Sydney,New South Wales,Australia", "city": "Sydney", "timezone": "Australia/Sydney", "language": "en"},
    "Canada": {"country": "CA", "location": "Toronto,Ontario,Canada", "city": "Toronto", "timezone": "America/Toronto", "language": "en"},
    "India": {"country": "IN", "location": "Mumbai,Maharashtra,India", "city": "Mumbai", "timezone": "Asia/Kolkata", "language": "en"},
    "Brazil": {"country": "BR", "location": "Sao Paulo,Brazil", "city": "São Paulo", "timezone": "America/Sao_Paulo", "language": "pt"},
    "Mexico": {"country": "MX", "location": "Mexico City,Mexico", "city": "Mexico City", "timezone": "America/Mexico_City", "language": "es"},
    "South Korea": {"country": "KR", "location": "Seoul,South Korea", "city": "Seoul", "timezone": "Asia/Seoul", "language": "ko"},
    "China": {"country": "CN", "location": "Shanghai,China", "city": "Shanghai", "timezone": "Asia/Shanghai", "language": "zh"},
    "Singapore": {"country": "SG", "location": "Singapore", "city": "Singapore", "timezone": "Asia/Singapore", "language": "en"},
    "UAE": {"country": "AE", "location": "Dubai,United Arab Emirates", "city": "Dubai", "timezone": "Asia/Dubai", "language": "en"},
}
GEO_ALIASES = {
    "united kingdom": "UK", "gb": "UK", "england": "UK", "britain": "UK", "great britain": "UK", "london": "UK",
    "usa": "US", "united states": "US", "america": "US", "jp": "Japan", "tokyo": "Japan", "korea": "South Korea",
    "kr": "South Korea", "de": "Germany", "fr": "France", "it": "Italy", "es": "Spain", "nl": "Netherlands",
    "au": "Australia", "ca": "Canada", "in": "India", "br": "Brazil", "mx": "Mexico", "cn": "China",
    "sg": "Singapore", "ie": "Ireland", "se": "Sweden", "ae": "UAE", "dubai": "UAE",
}


def geo_for(island: str) -> dict[str, str]:
    """Firecrawl country/location (+ Claude user_location fields) for an island; sensible default for unknowns."""
    if island in GEO:
        return dict(GEO[island])
    key = GEO_ALIASES.get((island or "").strip().lower())
    if key:
        return dict(GEO[key])
    s = (island or "").strip()
    if len(s) == 2 and s.isalpha():  # an ISO country code
        return {"country": s.upper(), "location": "", "language": "en"}
    return {"country": "US", "location": "", "language": "en"}  # Firecrawl's own default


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
    from backend.config import secret  # loads repo .env too (the key may live there)

    return bool(secret("FIRECRAWL_API_KEY")) and os.getenv("DARWIN_OFFLINE") != "1"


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

    from backend.config import secret

    fc = AsyncFirecrawl(api_key=secret("FIRECRAWL_API_KEY"), timeout=90)  # seconds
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


# --------------------------------------------------------------------------- #
# Research client (used by backend/research.py): search + markdown scrape, with a
# per-run credit budget, a global concurrency limit and 429/402 handling.
# Billing (docs/research/firecrawl.md): search = 2 credits per 10 results (rounded up),
# scrape (markdown) = 1 credit per page. Constructor timeout is SECONDS; per-call timeout is MS.
# --------------------------------------------------------------------------- #

MARKDOWN_MAX = 6000  # we keep at most this much page markdown (extraction truncates further)


class FirecrawlExhausted(RuntimeError):
    """402 (out of credits) or our own per-run credit cap reached."""


def _err_kind(e: BaseException) -> str:
    n = type(e).__name__
    if "RateLimit" in n or "429" in str(e)[:80]:
        return "rate_limit"
    if "PaymentRequired" in n or "402" in str(e)[:80]:
        return "payment"
    return "other"


def search_credits(limit: int) -> int:
    return 2 * max(1, -(-int(limit) // 10))


class FirecrawlResearcher:
    """Thin async wrapper around AsyncFirecrawl v2 for the research agent.

    `client` may be injected (tests use a fake). Credits are reserved BEFORE each call and refunded
    if the call raises, so the cap (env FIRECRAWL_MAX_CREDITS, default 200) is never exceeded.
    """

    def __init__(self, client: Any = None, *, max_credits: Optional[int] = None,
                 concurrency: Optional[int] = None) -> None:
        if client is None:
            from firecrawl import AsyncFirecrawl

            from backend.config import secret

            key = secret("FIRECRAWL_API_KEY")
            if not key:
                raise FirecrawlExhausted("FIRECRAWL_API_KEY not set")
            client = AsyncFirecrawl(api_key=key, timeout=60, max_retries=1)  # seconds
        self.client = client
        if max_credits is None:
            try:
                max_credits = int(os.getenv("FIRECRAWL_MAX_CREDITS", "200") or 200)
            except ValueError:
                max_credits = 200
        self.max_credits = max(0, max_credits)
        self.credits_used = 0
        self.exhausted = False          # 402 seen or cap reached
        self.rate_limited_hits = 0
        if concurrency is None:
            try:
                concurrency = int(os.getenv("FIRECRAWL_CONCURRENCY", "2") or 2)  # free plan: 2 browsers
            except ValueError:
                concurrency = 2
        self.sem = asyncio.Semaphore(max(1, concurrency))
        self._lock = asyncio.Lock()

    async def _reserve(self, n: int) -> None:
        async with self._lock:
            if self.exhausted:
                raise FirecrawlExhausted("firecrawl credits exhausted")
            if self.credits_used + n > self.max_credits:
                raise FirecrawlExhausted(f"credit cap {self.max_credits} reached")
            self.credits_used += n

    async def _refund(self, n: int) -> None:
        async with self._lock:
            self.credits_used = max(0, self.credits_used - n)

    async def _call(self, credits: int, fn, *args, **kwargs):
        await self._reserve(credits)
        last: Optional[BaseException] = None
        for attempt in range(3):
            try:
                async with self.sem:
                    return await fn(*args, **kwargs)
            except Exception as e:
                last = e
                kind = _err_kind(e)
                if kind == "payment":
                    self.exhausted = True
                    await self._refund(credits)
                    raise FirecrawlExhausted("firecrawl 402 payment required") from e
                if kind == "rate_limit" and attempt < 2:
                    self.rate_limited_hits += 1
                    await asyncio.sleep(4.0 * (attempt + 1) + 0.5 * attempt)
                    continue
                break
        await self._refund(credits)
        assert last is not None
        raise last

    async def search(self, query: str, island: str, limit: int = 5) -> list[dict]:
        geo = geo_for(island)
        limit = max(1, min(int(limit), 10))
        kwargs: dict[str, Any] = dict(limit=limit, sources=["web"], country=geo["country"],
                                      exclude_domains=EXCLUDE_DOMAINS, timeout=30000)  # ms
        if geo.get("location"):
            kwargs["location"] = geo["location"]
        res = await self._call(search_credits(limit), self.client.search, query, **kwargs)
        out: list[dict] = []
        for r in (getattr(res, "web", None) or []):
            md = getattr(r, "metadata", None)
            u = getattr(r, "url", None) or (getattr(md, "url", None) or getattr(md, "source_url", None) if md else None)
            u = clean_url(u or "")
            if not u:
                continue
            title = getattr(r, "title", None) or (getattr(md, "title", None) if md else None) or ""
            desc = getattr(r, "description", None) or (getattr(md, "description", None) if md else None) or ""
            out.append({"url": u, "title": clean_text(title, 200), "description": clean_text(desc, 500)})
        return out

    async def scrape_markdown(self, url: str) -> Optional[dict]:
        doc = await self._call(1, self.client.scrape, url, formats=["markdown"], only_main_content=True,
                               timeout=30000)  # ms
        md = getattr(doc, "metadata", None)
        status = getattr(md, "status_code", None) if md else None
        markdown = getattr(doc, "markdown", None) or ""
        if (status and int(status) >= 400) or not markdown.strip():
            return None
        title = (getattr(md, "title", None) if md else None) or ""
        return {"url": clean_url((getattr(md, "source_url", None) if md else None) or url) or url,
                "title": clean_text(title, 200), "markdown": markdown[:MARKDOWN_MAX]}
