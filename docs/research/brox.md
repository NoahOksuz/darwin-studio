# Brox.AI — research note (Darwin Studio)

Researched 2026-12-12. Use case: after the GA picks finalists, a human pastes them into
Ask Brox (app.brox.ai), runs a message test on digital-twin panels, and pastes or uploads the
results back into Darwin Studio. We never call Brox from code.

## Sources read

Marketing site (all fetched with curl, HTML converted to text):
- https://brox.ai/llms.txt
- https://brox.ai/llms-full.txt
- https://brox.ai/sitemap.xml, https://brox.ai/sitemap-0.xml, https://brox.ai/robots.txt
- https://brox.ai/ (home)
- https://brox.ai/platform/ (the Ask Brox page; there is no separate /ask-brox URL. It is the `#ask-brox` anchor)
- https://brox.ai/faq/
- https://brox.ai/simulations/
- https://brox.ai/provenance/
- https://brox.ai/why-not-your-own-llm/
- https://brox.ai/security/, /finance/, /pharma/, /sports/, /manifesto/ (grepped)
- https://brox.ai/terms-of-use/ (grepped for API / scraping / export)
- Probed, returned 404 or no DNS: https://brox.ai/pricing, https://brox.ai/docs, https://brox.ai/api,
  https://api.brox.ai (404), https://docs.brox.ai (no DNS), https://help.brox.ai (no DNS)
- https://app.brox.ai/ (an empty SPA shell, about 1 KB, login only. Not explored further: ToS forbids reverse engineering)

Public findings library (shows what real Ask Brox output looks like):
- https://reports.brox.ai/ and https://reports.brox.ai/llms.txt
- https://reports.brox.ai/llms-insights.txt, https://reports.brox.ai/llms-studies.txt
- https://reports.brox.ai/audiences
- https://reports.brox.ai/topics/message-testing
- https://reports.brox.ai/insights/paid-car-insurance-claim-premium-rise-90-percent-shop-six-week-wait-29 (+ `.csv`, `.json`, `.md`)
- https://reports.brox.ai/studies/tech-brand-tagline-testing
- https://reports.brox.ai/en/case-studies/tech-brand-tagline-testing (the full message-test report)
- https://reports.brox.ai/studies/mars-colony-message-testing

Third-party (for pricing only):
- https://venturebeat.com/data/market-research-is-too-slow-for-the-ai-era-so-brox-built-60-000-identical-digital-twins-of-real-people-you-can-survey-instantly-repeatedly (May 2026)
- https://www.emarketer.com/content/brox-s-60-000-digital-humans-could-reshape-how-brands-predict-behavior (seen only as a search snippet)
- https://www.startuphub.ai/agent-ready-index/brox (agent-readiness grade "D (54/100)", no API listed)

## Verdict on build-prompt claims

| Claim | Status | Evidence |
|---|---|---|
| No public API / SDK / MCP | **Verified (absence)** | None of the brox.ai pages, the llms.txt files or the FAQ mention an API, SDK, MCP, webhooks or integrations. /api and /docs return 404, api.brox.ai returns 404, docs/help subdomains have no DNS. ToS §(v) forbids "any manual or automated software ... to scrape or download data", and §(iv) forbids reverse engineering. **Do not automate app.brox.ai.** |
| Access via app.brox.ai, plain-English "Ask Brox" | **Verified** | The "Login" link is `https://app.brox.ai`. Platform page: "Ask Brox is the natural-language interface to 30,000 real-human digital twins. Type any question or scenario..." and "Type any question or scenario into Ask Brox in plain English. No setup, no discussion guide, no field." Also: "Brox is a web app. There's nothing to install." |
| Self-service reports under 15 minutes | **Verified** | Platform: "<15 min For a full Ask Brox report". FAQ: "dashboards with metrics and Decision Drivers in under 15 minutes". Complex simulations take 24–72 h (platform/FAQ/simulations), but llms.txt says "roughly 24–48 hours", so the site contradicts itself. |
| Message testing of 30+ variants | **Verified, with a caveat** | Platform, "Message and creative resonance": "Test 30-plus message variants across audience segments **in days, not quarters**". So 30+ variants is not promised in a single 15-minute run. Concept testing: "Test 50-plus product, feature or service concepts simultaneously". |
| Scores creative on appeal, believability, clarity, brand fit, intent | **Verified as marketing copy**: "Score creative on appeal, believability, clarity, brand fit and intent." The published tagline study actually used **sentiment (1–5 mean), brand association (% correct attribution), tagline–brand fit (% yes), message clarity (1–5 mean), purchase impact**, plus segments. Metric names and scales therefore vary from study to study. Ask for ours explicitly. |
| "Decision Drivers" traced to real interview quotes | **Verified, with a nuance** | Platform: "Every insight comes with a 'why', the specific reasons traced back to real things real people said in real interviews." Public reports show a **predicted (synthetic) twin answer**, then "*Predicted from this line in the interview:*" plus the real interview line and a demographic tag. So the main quote is model output, and only the supporting line is a real human quote. Label them that way in our UI. |
| Panels in US, UK, Japan, Turkey | **Verified** | llms.txt: "30,000+ active digital twins across the US, UK, Japan and Turkey". The /audiences page lists 30 public audiences. Most are US. GB has "G.B. nat. rep." and "Tech". JP has "Japan nat. rep.", "Streaming" and "TV & Social Media". TR has "Finance" and "Streaming". VentureBeat (May 2026) reports **60,000** twins, which conflicts with the site's 30,000+. JP/TR depth looks thin. |
| Image / video testing not documented | **Verified (absence)** | No page says you can upload an image or video stimulus. "Creative" appears ("Score creative...", sports "test creative", why-not page lists "ad creative testing" as a validated task), but every public message test uses **text** stimuli (taglines, frames, messengers). Treat image/video as UNVERIFIED and send copy plus a text description of the visual. |

## Pricing, limits, access

- No public pricing page (/pricing returns 404). Home page: "how much it costs (it's a lot)". Access only through "Schedule a demo" by email to humans@brox.ai.
- VentureBeat (third party, May 2026): "blanket flat fees, starting at a minimum of $100,000 per year", up to "$1.5 million per year", and "Clients are granted unlimited usage during the contract period." The site also says "Unlimited, no incremental cost" per scenario.
- Rate limits: none published (UNVERIFIED).
- Auth: user login at app.brox.ai. There are no API keys and no env vars. **Darwin Studio needs no BROX_* env var.**
- For the hackathon: we have no account, and we must not create one. The integration is a human copy/paste loop, and it needs a mock or fixture path for the demo.

## What Brox output looks like (for the import parser)

### Ask Brox app export: UNVERIFIED
I found nothing on whether the logged-in app exports CSV, PDF, XLSX or PPTX. Marketing copy says only "dashboard", "complete report", "interactive output", "Click to source".

### Public library exports (verified, real shape, a good proxy)
Each insight on reports.brox.ai publishes `<slug>.csv`, `<slug>.json` and `<slug>.md`. llms.txt describes them as "tabulation as CSV and JSON (question, option, count, percentage, base — never per-person rows)". The JSON carries `"engine": "ask_brox"`, so these appear to be Ask Brox runs.

CSV header and rows (verbatim):
```
source,question,option,count,pct,base
tabulation,q3,1 (not at all likely),197,98.5,200
tabulation,q3,7 (extremely likely),3,1.5,200
finding f1,"90.0% (180 of 200) were very likely to shop ...",all,,90,200
finding f4,"39.3% of men (24 of 61) ...",Men,,39.3,61
```
Note the quirk: on `finding` rows, `question` holds the claim text, `option` holds the segment ("all"/"Men"), `count` is empty and `pct` is the headline value.

JSON top-level keys: `slug, url, title, question, answer, fielded_at, published_at, modified_at,
audience{title,country,n}, engine, author, reviewer, findings[{anchor,claim,value,unit,base,segment}],
tabulation[{question,option,count,pct,base}]` (plus more after the tabulation, not inspected).

The .md version contains "What they said" quote blocks: a synthetic answer, then `*Predicted from this line in the interview:* "..."`, then `— Woman, 65 and over, Minnesota, ... · supports f1`.

### Score scales actually seen (the parser must normalise all of them)
- Mean on a 1–5 scale ("2.54 Mean Sentiment (1–5)", "trust (of 5)", "1.3/5")
- Distribution on 1–7 Likert, with top-2-box reported as % ("6 or 7 on a 7-point scale")
- "(of 10)" scale ("7.8 — switch likelihood (of 10)")
- Percentages 0–100 with a base ("49.5% Yes", "(base 762)", "180 of 200")
- Signed index ("-23.5 — mean reaction score"), probably −100..+100 (UNVERIFIED range)
- Text labels ("Vague / Generic 66%")

## (1) Export template: paste into Ask Brox (3 finalists x 3 markets)

Design rules: plain English (Ask Brox auto-decomposes questions); text stimuli only; fix the scales and the output table so the reply is machine-parsable; ask for base sizes and driver quotes explicitly; one panel per market. Darwin Studio renders this from the finalists.

```text
Message test: 3 ad concepts for {BRAND} ({CATEGORY}). Please run this on three panels:
US nat. rep., G.B. nat. rep., Japan nat. rep. (substitute the closest available panel per market
and tell me which one you used). Audience filter: {AUDIENCE e.g. "adults 18-44 who bought coffee
out in the last month"}.

Show each concept on its own, in random order, without naming the other concepts.

CONCEPT A (id: {ID_A})
Headline: {HEADLINE_A}
Body: {BODY_A}
Visual (described, not shown): {VISUAL_DESC_A}
Call to action: {CTA_A}

CONCEPT B (id: {ID_B})
... same fields ...

CONCEPT C (id: {ID_C})
... same fields ...

For each concept, ask every twin:
1. Appeal: How much do you like this ad? 1-5 (1 = not at all, 5 = very much)
2. Believability: How believable is what this ad says? 1-5
3. Clarity: How clear is the message? 1-5
4. Brand fit: How well does this ad fit {BRAND}? 1-5
5. Intent: How likely are you to {ACTION e.g. "try this drink"} after seeing it? 1-5
6. In one sentence, why?

Then ask: Which ONE of A, B, C would most make you {ACTION}?

Please return, in addition to the dashboard, a single table with exactly these columns
(one row per concept per market, means to 2 decimals, top2 = % scoring 4 or 5):
concept_id, market, panel, base, appeal_mean, appeal_top2, believability_mean, believability_top2,
clarity_mean, clarity_top2, brand_fit_mean, brand_fit_top2, intent_mean, intent_top2, preferred_pct
Then list the top 3 Decision Drivers per concept per market, each with one twin quote and the
interview line it was predicted from, formatted as:
[concept_id | market] driver: <driver> | share: <x%> | quote: "<...>" | source line: "<...>"
```

## (2) Tolerant import format

### Preferred: CSV (our canonical columns)
```
concept_id,market,metric,value,scale,base,segment,note
c-7f3a,US,appeal,3.42,1-5,200,all,
c-7f3a,US,appeal_top2,48.5,pct,200,all,
c-7f3a,JP,intent,0.61,0-1,180,all,
c-7f3a,GB,driver,,,200,all,"price feels fair | share 31% | quote: ""..."""
```
- `metric` ∈ appeal, believability, clarity, brand_fit, intent, preferred, sentiment, purchase_intent, or anything else (unknown metrics are kept and shown, but not scored). The parser maps aliases: like/liking/sentiment→appeal; trust/credib*/believ*→believability; understand*/clear*→clarity; fit/brand fit/brand_fit→brand_fit; purchase/buy/likelihood/consider*/intent→intent.
- `scale` ∈ `1-5`, `1-7`, `1-10`, `0-10`, `0-100`, `pct`, `0-1`, `-100..100`. If blank, the parser infers it (see below).
- **Also accept the Brox public CSV shape** (`source,question,option,count,pct,base`) and the **wide table** we request in the template (`concept_id, market, ..._mean, ..._top2`). Detect the shape from the header.

### Free-text paste heuristics
1. Normalise unicode (NFKC), replace en/em dashes with `-`, strip markdown bullets and `|` table pipes, and turn "<1%" into 0.5.
2. Find the concept from `concept_id`, an "A/B/C" label, or a fuzzy match (rapidfuzz ≥ 85) against finalist headlines.
3. Find the market from tokens: US/USA/United States/America → US; UK/GB/Great Britain/Britain/England → GB; JP/Japan/日本 → JP; TR/Turkey/Türkiye → TR. Panel names like "G.B. nat. rep." count. Remember the last seen concept and market as context for the lines that follow.
4. Find the metric from the alias table above within the same line.
5. Read the value and scale with regexes, in priority order:
   - `(\d+(?:\.\d+)?)\s*(?:/|out of|of)\s*(5|7|10|100)` → value on 1..N
   - `\((?:1|0)\s*[-–]\s*(5|7|10|100)\)` near a number → that scale
   - `(\d+(?:\.\d+)?)\s*%` → pct; `(\d+)\s+of\s+(\d+)` → count/base → pct and base
   - `base\s*:?\s*(\d+)` or `n\s*=\s*(\d+)` → base
   - signed `[-+]\d` together with "index/net/reaction score" → -100..100
   - bare number with no scale: ≤1 → 0-1; ≤5 → 1-5; ≤7 with "7-point" in the text → 1-7; ≤10 → 0-10; else 0-100 (flag as `inferred`).
6. Driver lines: anything with `driver`, `because`, `why` or a quote mark goes to `drivers[]`. Split the pasted "predicted" quote from the "Predicted from this line in the interview" source line.
7. Normalise every score to 0..1: `(v - lo) / (hi - lo)`. Keep `raw_value`, `scale` and `scale_inferred: bool`.
8. Never fail the whole import. Return `rows`, `warnings[]` (unparsed lines) and `coverage` (which concept x market x metric cells are filled), and let the UI ask the user to fix gaps.

### Minimal Python (stdlib only, ready to adapt)
```python
import csv, io, re, unicodedata
from dataclasses import dataclass, field

MARKETS = {"us": "US", "usa": "US", "united states": "US", "america": "US",
           "uk": "GB", "gb": "GB", "united kingdom": "GB", "great britain": "GB", "britain": "GB", "g.b.": "GB", "england": "GB",
           "jp": "JP", "japan": "JP", "日本": "JP", "tr": "TR", "turkey": "TR", "türkiye": "TR"}
METRICS = [("brand_fit", r"brand[\s_-]*fit|\bfit\b"), ("believability", r"believ|credib|trust"),
           ("clarity", r"clarity|clear|understand"), ("intent", r"intent|purchase|buy|likel|consider"),
           ("appeal", r"appeal|lik(e|ing)|sentiment"), ("preferred", r"prefer")]
SCALES = {"1-5": (1, 5), "1-7": (1, 7), "1-10": (1, 10), "0-10": (0, 10), "0-100": (0, 100),
          "pct": (0, 100), "0-1": (0, 1), "-100..100": (-100, 100)}

@dataclass
class Score:
    concept_id: str | None; market: str | None; metric: str; raw: float; scale: str
    base: int | None = None; inferred: bool = False
    @property
    def norm(self) -> float:
        lo, hi = SCALES[self.scale]; return max(0.0, min(1.0, (self.raw - lo) / (hi - lo)))

@dataclass
class ImportResult:
    scores: list[Score] = field(default_factory=list)
    drivers: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("–", "-").replace("—", "-").replace("<1%", "0.5%")
    return re.sub(r"^[\s>*\-•|#]+", "", s).replace("|", " ").strip()

def _market(s: str):
    for k, v in MARKETS.items():
        # 2-letter codes only in upper case ("US", not the word "us"); names case-insensitively
        pat, flags = (k.upper(), 0) if len(k) <= 3 and k.isalpha() else (k, re.I)
        if re.search(rf"(?<![A-Za-z]){re.escape(pat)}(?![A-Za-z])", s, flags): return v
    return None

def _metric(s: str):
    for name, rx in METRICS:
        if re.search(rx, s, re.I): return name
    return None

def _value(s: str):
    if m := re.search(r"(-?\d+(?:\.\d+)?)\s*(?:/|out of|of)\s*(5|7|10|100)\b", s):
        n = m.group(2); return float(m.group(1)), {"5": "1-5", "7": "1-7", "10": "0-10", "100": "0-100"}[n], False
    if m := re.search(r"(\d+)\s+of\s+(\d+)", s):
        return 100 * int(m.group(1)) / int(m.group(2)), "pct", False
    if m := re.search(r"(-?\d+(?:\.\d+)?)\s*%", s): return float(m.group(1)), "pct", False
    if m := re.search(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?![\w.%])", s):
        v = float(m.group(1))
        if v < 0 or re.search(r"index|net|reaction score", s, re.I): return v, "-100..100", True
        if re.search(r"\(1\s*-\s*5\)", s): return v, "1-5", False
        if re.search(r"7-point|\(1\s*-\s*7\)", s): return v, "1-7", False
        scale = "0-1" if v <= 1 else "1-5" if v <= 5 else "0-10" if v <= 10 else "0-100"
        return v, scale, True
    return None

def parse_paste(text: str, concept_ids: dict[str, str]) -> ImportResult:
    """concept_ids maps labels/aliases ("A", "c-7f3a", headline) -> concept_id."""
    res, ctx_c, ctx_m, ctx_b = ImportResult(), None, None, None
    for raw in text.splitlines():
        line = _clean(raw)
        if not line: continue
        new_c = new_m = False
        for alias, cid in concept_ids.items():
            # short labels like "A" must match case-sensitively, else the article "a" matches
            flags = 0 if len(alias) <= 2 else re.I
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", line, flags): ctx_c, new_c = cid, True; break
        if m := _market(line): ctx_m, new_m = m, True
        if b := re.search(r"\b(?:base|n)\s*[:=]?\s*(\d+)", line, re.I): ctx_b = int(b.group(1))
        elif new_c or new_m: ctx_b = None
        if re.search(r"driver|because|predicted from|[\"“]", line, re.I):
            res.drivers.append({"concept_id": ctx_c, "market": ctx_m, "text": line}); continue
        metric = _metric(line); val = _value(re.sub(r"\(?\b(base|n)\s*[:=]?\s*\d+\)?", "", line, flags=re.I))
        if metric and val:
            res.scores.append(Score(ctx_c, ctx_m, metric, val[0], val[1], ctx_b, val[2]))
        elif re.search(r"\d", line) and not (new_c or new_m): res.warnings.append(raw)
    return res

def parse_csv(text: str) -> ImportResult:
    res = ImportResult(); rows = list(csv.DictReader(io.StringIO(text)))
    if not rows: return res
    hdr = {h.strip().lower() for h in rows[0]}
    for r in rows:
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            if {"metric", "value"} <= hdr:                      # canonical long format
                if r["metric"] == "driver": res.drivers.append(r); continue
                v = float(r["value"]); sc = r.get("scale") or _value(r["value"])[1]
                res.scores.append(Score(r.get("concept_id"), r.get("market"), _metric(r["metric"]) or r["metric"],
                                        v, sc, int(r["base"]) if r.get("base") else None, not r.get("scale")))
            elif any(h.endswith("_mean") for h in hdr):         # wide table from our template
                for h, val in r.items():
                    if h.endswith(("_mean", "_top2")) and val:
                        sc = "1-5" if h.endswith("_mean") else "pct"
                        res.scores.append(Score(r.get("concept_id"), _market(r.get("market", "")) or r.get("market"),
                                                h.rsplit("_", 1)[0] + ("" if sc == "1-5" else "_top2"), float(val), sc,
                                                int(r["base"]) if r.get("base") else None))
            elif {"source", "question", "option", "pct"} <= hdr:  # Brox public tabulation CSV
                res.drivers.append(r) if r["source"].startswith("finding") else res.scores.append(
                    Score(None, None, f'{r["question"]}:{r["option"]}', float(r["pct"]), "pct",
                          int(r["base"]) if r["base"] else None))
            else: res.warnings.append(str(r))
        except (ValueError, KeyError): res.warnings.append(str(r))
    return res
```
(Tested in the scratchpad against a sample paste and all three CSV shapes; it is stdlib only and Python 3.12 compatible.)

## Gotchas
- **No programmatic path exists.** Darwin Studio must ship (a) a "Copy Ask Brox prompt" button, (b) a paste/upload import box, and (c) a bundled fixture (`brox_sample.csv`) so the demo works without an account. Label fixture data clearly as simulated.
- ToS forbids scraping and reverse engineering. Do not script app.brox.ai, and do not bulk-crawl reports.brox.ai (it is fine to cite single public pages by hand).
- Brox calls twins "clones" on reports.brox.ai and "digital twins" on brox.ai. Accept both words in the parser.
- Metric names and scales are study-specific (1–5 means, 1–7 top-2-box, of 10, %, signed index). Always store the raw value, the scale and an `inferred` flag.
- Bases in public studies are about 47–762. JP/TR panels look small or thin, so show the base and grey out cells with base < 50.
- Quotes are predicted text. Only the "Predicted from this line in the interview" line is a real human utterance.
- The "30+ variants in days" claim is not the same as the "<15 min" report claim. Our 3x3 test is small, but plan for minutes to hours per market.
- Image/video stimuli are undocumented. Send text plus a visual description.
- Pricing (≥$100k/yr) comes only from third-party press and is unconfirmed on brox.ai.
