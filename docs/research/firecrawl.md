# Firecrawl — research note (Darwin Studio)

Researched 2026-12-12. Use case: (a) web search for e.g. "London specialty coffee winter drink"
competitor ads / cafe menus / reviews, (b) LLM-extract structured items
`{source_url, text, kind: competitor_ad|review, sentiment?}`.

## Sources actually read

- https://docs.firecrawl.dev/llms.txt (index; v2 is current, v1 only kept as legacy OpenAPI specs)
- https://docs.firecrawl.dev/_llms/en/v2.txt and https://docs.firecrawl.dev/_llms/en/v2/documentation.txt (indexes)
- https://docs.firecrawl.dev/sdks/python.md
- https://docs.firecrawl.dev/features/search.md
- https://docs.firecrawl.dev/features/llm-extract.md (JSON mode)
- https://docs.firecrawl.dev/developer-guides/usage-guides/choosing-the-data-extractor.md
- https://docs.firecrawl.dev/billing.md
- https://docs.firecrawl.dev/rate-limits.md
- https://docs.firecrawl.dev/mcp-server/keyless.md
- https://docs.firecrawl.dev/api-reference/v2-openapi.json (request/response schemas below come from it)
- https://pypi.org/pypi/firecrawl-py/json and https://pypi.org/pypi/firecrawl/json
- SDK source: wheel `firecrawl-4.61.0-py3-none-any.whl` downloaded (not installed/executed) and read:
  `firecrawl/__init__.py`, `client.py`, `v2/client_async.py`, `v2/types.py`,
  `v2/methods/aio/search.py`, `v2/utils/http_client_async.py`, `v2/utils/error_handler.py`
- One live keyless request: `POST https://api.firecrawl.dev/v2/search` with no auth header, 200 OK (see below).

## Install

```bash
pip install firecrawl          # docs now use this name; current version 4.61.0
# pip install firecrawl-py     # same SDK, same version 4.61.0, older package name; both still on PyPI
```

`requires_python >=3.8`. Dependencies: requests, httpx, aiohttp, pydantic>=2, python-dotenv,
websockets, nest-asyncio, certifi.

## SDK surface (v2, firecrawl 4.61.0)

```python
from firecrawl import Firecrawl, AsyncFirecrawl          # current classes
from firecrawl import FirecrawlApp, AsyncFirecrawlApp    # aliases: FirecrawlApp = Firecrawl (client.py:595)
from firecrawl import V1FirecrawlApp, AsyncV1FirecrawlApp  # legacy v1 API; don't use
from firecrawl import (FirecrawlError, BadRequestError, UnauthorizedError, PaymentRequiredError,
                       WebsiteNotSupportedError, RequestTimeoutError, RateLimitError,
                       InternalServerError)              # all subclass FirecrawlError
```

Constructor (both classes):
`AsyncFirecrawl(api_key: str | None = None, api_url: str = "https://api.firecrawl.dev", timeout: float | None = None, max_retries: int = 3)`
- `api_key=None` falls back to `os.getenv("FIRECRAWL_API_KEY")`.
- `timeout` here is **seconds** (httpx client timeout). The `timeout` **argument of search/scrape is milliseconds** (sent to the API).
- If no key at all, the client still builds and just omits the `Authorization` header (keyless mode, see below). It does **not** raise.

Methods we need (async signatures from `v2/client_async.py`):

```python
await fc.search(query: str, **kwargs) -> SearchData
#   kwargs map to SearchRequest: sources, categories, include_domains, exclude_domains,
#   limit (SDK default 5; API default 10), tbs, location, country, ignore_invalid_urls,
#   timeout (ms, SDK default 300000), highlights, scrape_options (dict or ScrapeOptions), enterprise
await fc.scrape(url: str, **kwargs) -> Document
#   kwargs -> ScrapeOptions: formats, only_main_content, include_tags, exclude_tags, max_age,
#   wait_for, mobile, timeout (ms), location, block_ads, proxy, store_in_cache, ...
```

Response objects are pydantic models; the SDK converts camelCase -> snake_case
(`sourceURL` -> `metadata.source_url`, `statusCode` -> `metadata.status_code`).

- `SearchData.web: list[SearchResultWeb | Document]`, also `.news`, `.images`. **`SearchData.data` raises AttributeError** (the docs' "location" example that loops `search_result.data` is wrong for the v2 SDK).
- `SearchResultWeb`: `url, title, description, position, category`.
- If the search used `scrape_options`, each web item becomes a `Document` instead
  (`markdown, html, json, summary, links, metadata, warning, ...`) and **has no top-level `.url`**;
  use `doc.metadata.url` / `doc.metadata.source_url` (plus `metadata.title`, `metadata.status_code`).
- `Document.json`: the extracted object when a `{"type": "json", ...}` format was requested.

## Structured extraction: which tool

From "Choosing the Data Extractor": `/scrape` JSON mode = Active (single URL, sync, 5 credits/page);
`/agent` = Active (async, autonomous, dynamic pricing, 5 free runs/day);
**`/extract` = "Use `/agent` instead"** (still in the v2 OpenAPI as `POST /v2/extract`, `urls` required,
token-priced at 1 credit = 15 tokens, but no longer in the docs nav). **Use JSON mode via scrape (or via
search `scrape_options`) — do not build on `/extract`.**

v2 change: schema goes **inside the format object**: `formats: [{"type": "json", "schema": {...}, "prompt": "..."}]`.
The v1 `jsonOptions` parameter does not exist in v2. Schema is JSON Schema ("OpenAI's format");
`prompt`-only (no schema) also works. Pydantic: pass `Model.model_json_schema()`. SDK keeps dict
formats as-is (verified in `ScrapeOptions.validate_formats`).

## REST endpoints (v2)

Base URL `https://api.firecrawl.dev/v2`. Auth: `Authorization: Bearer fc-...` (OpenAPI securityScheme
`bearerAuth`). Env var convention: `FIRECRAWL_API_KEY`.

### POST /v2/search

Request (required: `query`):
```json
{
  "query": "London specialty coffee winter drink",
  "limit": 10,                          // default 10; per source type if multiple sources
  "sources": ["web"],                   // web | news | images | alexandria
  "categories": ["pdf"],                // optional: research | pdf | developer | gov
  "includeDomains": ["..."],            // hostnames only; mutually exclusive with excludeDomains
  "excludeDomains": ["..."],
  "tbs": "qdr:m",                       // qdr:h|d|w|m|y, sbd:1, cdr:1,cd_min:MM/DD/YYYY,cd_max:...
  "location": "London,England,United Kingdom",
  "country": "GB",                      // ISO code, default "US" -> set it for UK results
  "timeout": 60000,                     // ms, default 60000
  "ignoreInvalidURLs": false,
  "highlights": true,                   // default true (query-relevant passages)
  "scrapeOptions": { "formats": [ ... ] }  // any /scrape option; scrapes every result
}
```
Response 200 (verified live, keyless):
```json
{"success": true,
 "data": {"web": [{"url": "https://artistcafelondon.co.uk/winter-vibes/",
                   "title": "Winter Drinks in Shoreditch & Old Street",
                   "description": "Winter Drinks in Shoreditch & Old Street · Peppermint Mocha · ...",
                   "position": 3}]},
 "id": "01a26a3f-...", "creditsUsed": 2}
```
With `scrapeOptions`, web items additionally carry `markdown`, `html`, `links`, `json` (UNVERIFIED that
`json` appears per item — the OpenAPI web-item schema lists markdown/html/rawHtml/links/screenshot/
audio/video/metadata but not `json`; the SDK's search parser does handle a `json` key, and docs say
"Every option in scrape endpoint is supported by this search endpoint through scrapeOptions" and bill
"JSON mode: 4 additional credits per webpage" on search) and `metadata: {title, description, sourceURL, url, statusCode, error}`.
`news` items: `title, snippet, url, date, imageUrl, position`. Error codes documented: 408, 500 (+ global 400/401/402/429).

### POST /v2/scrape

Request: `url`, `formats` (default `[{"type":"markdown"}]`), `onlyMainContent` (default true),
`includeTags`, `excludeTags`, `maxAge` (ms, default 172800000 = 2 days cache), `waitFor`, `mobile`,
`timeout` (ms, default 60000, min 1000, max 300000), `location: {country, languages}`, `blockAds` (true),
`proxy` ("auto"), `storeInCache` (true), `parsers` (["pdf","image"]).
Response:
```json
{"success": true,
 "data": {"json": { ...matches schema... },
          "markdown": "...",
          "metadata": {"title": "...", "sourceURL": "https://...", "url": "https://...", "statusCode": 200, "ogTitle": "..."}}}
```

## Pricing / credits (billing.md)

- Search: **2 credits / 10 results**, rounded up (1–10 results = 2).
- Scrape: 1 credit / page; **JSON format +4 → 5 credits / page**. Stacks with other modifiers.
- Search with `scrapeOptions`: search cost + per-result scrape cost (JSON: 5/result).
  Example: search limit 5 + JSON per result = 2 + 5*5 = 27 credits.
- Charged only if a document is returned (403/404 target pages still return a document and are charged; check `metadata.statusCode`).
- LinkedIn/Instagram/TikTok/X results are "provider-routed" and billed at provider rates — add them to
  `excludeDomains` to keep costs predictable.
- Free plan: 1,000 credits/month, no card, 402 when exhausted (no pay-as-you-go). Paid plans: Hobby 5k,
  Standard 100k, Growth 500k, Scale 1M credits/month; dollar prices only on https://www.firecrawl.dev/pricing (not read: UNVERIFIED).

## Rate limits (rate-limits.md)

Requests/minute per team: Free plan: `/scrape` 10, `/search` 10, `/map` 10, `/crawl` 2, `/agent` 2
(extract shares agent limit; batch scrape shares crawl limit). Hobby 100/100; Standard 500/500.
Concurrent browsers: Free 2, Hobby 5, Standard 25. Exceeding either -> HTTP 429 (`RateLimitError`).
Queue time counts against the request `timeout`.

**Keyless (no API key)**: official SDKs/REST allow **search, scrape, parse, interact** without a key;
capped per IP per day by a request count and a credit count (exact numbers not published: UNVERIFIED),
429 when exceeded. Everything else (crawl, extract, map, batch, agent) needs a key. Verified: a keyless
`POST /v2/search` returned 200 with `creditsUsed: 2`. Keyless JSON-format scrape is implied allowed
("JSON extraction cost more ... reaches the credit cap sooner") but not tested: UNVERIFIED.

## Gotchas

1. No key does not mean offline: the SDK silently goes keyless and still makes network calls. Gate the
   offline fallback on our own check (`os.getenv("FIRECRAWL_API_KEY")` and/or a `DARWIN_OFFLINE=1` flag),
   and also fall back on any `FirecrawlError` / timeout (429 or 402 are likely during a demo).
2. Two timeout units: constructor `timeout` = seconds; per-call `timeout` = milliseconds. SDK search default is 300000 ms; set it lower.
3. SDK `search()` default `limit=5`; API default is 10.
4. Web results are `SearchResultWeb` (with `.url`) without scrape_options, `Document` (with `.metadata.url`) with them. Handle both.
5. `country` defaults to `US`; set `country="GB"` + `location="London,England,United Kingdom"`.
6. Result URLs can carry tracking params (live result had `?srsltid=...`); strip before dedupe.
7. Scraped page text is untrusted; LLM-extracted `text` may be paraphrased/hallucinated. `checkPromptInjection` exists (+4 credits) if needed.
8. `/extract` is deprecated in favour of `/agent`; JSON mode via scrape is the stable path. Use v2, not v1 (`jsonOptions` gone).
9. Free plan concurrency is 2 browsers and 10 req/min: cap our `asyncio.Semaphore` at 2.
10. `maxAge` default caches pages for 2 days — fine for us (faster, same cost).

## Minimal async code (ready to adapt)

```python
# backend/app/research/firecrawl_client.py
import asyncio, os, json
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit, urlunsplit
from pydantic import BaseModel, Field
from firecrawl import AsyncFirecrawl, FirecrawlError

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
SAMPLE = Path(__file__).with_name("sample_market_items.json")  # bundled offline data

def _clean(url: str) -> str:
    p = urlsplit(url); return urlunsplit((p.scheme, p.netloc, p.path, "", ""))

async def gather_market_items(query: str, n_pages: int = 4) -> list[dict]:
    key = os.getenv("FIRECRAWL_API_KEY")
    if not key or os.getenv("DARWIN_OFFLINE") == "1":
        return json.loads(SAMPLE.read_text())                  # offline fallback
    fc = AsyncFirecrawl(api_key=key, timeout=90)                # seconds
    try:
        # 1) search: 2 credits per 10 results
        res = await fc.search(
            query, limit=n_pages, sources=["web"],
            location="London,England,United Kingdom", country="GB",
            exclude_domains=["linkedin.com", "instagram.com", "tiktok.com", "x.com", "twitter.com"],
            timeout=30000,                                       # ms
        )
        urls = [r.url for r in (res.web or []) if getattr(r, "url", None)]
        # 2) JSON-mode scrape each result: 5 credits/page; free plan = 2 concurrent browsers
        sem = asyncio.Semaphore(2)
        async def one(url: str) -> list[dict]:
            async with sem:
                try:
                    doc = await fc.scrape(
                        url,
                        formats=[{"type": "json", "schema": PageItems.model_json_schema(),
                                  "prompt": EXTRACT_PROMPT}],
                        only_main_content=True, timeout=45000,  # ms
                    )
                except FirecrawlError:
                    return []
            data = doc.json or {}
            src = _clean((doc.metadata.source_url if doc.metadata else None) or url)
            out = []
            for it in (data.get("items") or []):
                try:
                    out.append({"source_url": src, **Item.model_validate(it).model_dump()})
                except Exception:
                    continue
            return out
        pages = await asyncio.gather(*(one(u) for u in urls))
        items = [i for page in pages for i in page]
        return items or json.loads(SAMPLE.read_text())
    except (FirecrawlError, asyncio.TimeoutError, OSError):
        return json.loads(SAMPLE.read_text())
```

Alternative one-call version: pass
`scrape_options={"formats": [{"type": "json", "schema": PageItems.model_json_schema(), "prompt": EXTRACT_PROMPT}]}`
to `search()`; then each `res.web[i]` is a `Document` -> read `doc.json` and `doc.metadata.url`.
Same credits (2 + 5/result) but less control and the per-item `json` field is UNVERIFIED in the OpenAPI schema.

Raw REST equivalent (httpx) if we want to skip the SDK:
```python
async with httpx.AsyncClient(base_url="https://api.firecrawl.dev/v2", timeout=90,
        headers={"Authorization": f"Bearer {key}"}) as c:
    r = await c.post("/search", json={"query": q, "limit": 4, "country": "GB",
                                       "location": "London,England,United Kingdom"})
    web = r.json()["data"]["web"]            # [{url,title,description,position}]
    r = await c.post("/scrape", json={"url": web[0]["url"],
        "formats": [{"type": "json", "schema": PageItems.model_json_schema(), "prompt": EXTRACT_PROMPT}]})
    items = r.json()["data"]["json"]["items"]; src = r.json()["data"]["metadata"]["sourceURL"]
```
