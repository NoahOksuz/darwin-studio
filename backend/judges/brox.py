"""brox.ai real-person twins — MANUAL export/import only (docs/research/brox.md).

brox has no public API and its ToS forbids automating/scraping app.brox.ai. A human copies the
prompt from export_finalists() into Ask Brox, then pastes results back into parse_import().

Honesty:
  * Reactions: judge=SOURCE_LABELS["brox_manual"], judge_kind="brox", simulated=False.
  * Twin answers are *predicted* text (model output); only "Predicted from this line in the
    interview" lines are real human utterances. Provenance says which one a quote is.
  * We never fabricate results: no data in -> no reactions out (just warnings).
"""
from __future__ import annotations

import csv
import io
import os
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Literal, Optional

from backend.models import SOURCE_LABELS, Ad, Reaction, Run

CORE_METRICS = ["appeal", "believability", "clarity", "brand_fit", "intent"]
METRIC_LABELS = {
    "appeal": "Appeal: How much do you like this ad?",
    "believability": "Believability: How believable is what this ad says?",
    "clarity": "Clarity: How clear is the message?",
    "brand_fit": "Brand fit: How well does this ad fit {brand}?",
    "intent": "Purchase intent: How likely are you to try this drink after seeing it?",
}
PANELS = {"UK": "G.B. nat. rep.", "Japan": "Japan nat. rep.", "US": "US nat. rep.", "Turkey": "Turkey panel"}

# --------------------------------------------------------------------------- #
# API stub — brox has NO public API. Do not invent one.
# --------------------------------------------------------------------------- #


def brox_api_configured() -> bool:
    return bool(os.getenv("BROX_API_URL") and os.getenv("BROX_API_KEY"))


async def fetch_results_via_api(run: Run) -> list[Reaction]:
    """STUB. brox has no documented public API (verified 2026-12-12). If BROX_API_URL/BROX_API_KEY
    are ever provided, this is where an integration would go once real API docs exist."""
    if brox_api_configured():
        raise NotImplementedError("needs brox API docs")
    raise RuntimeError("brox has no public API; use export_finalists() + parse_import() (manual)")


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #


def _finalists(run: Run) -> list[tuple[str, Ad]]:
    labels = dict(run.finals.labels or {})
    if not labels:
        labels = {chr(65 + i): aid for i, aid in enumerate(run.finals.finalist_ids)}
    out = []
    for label in sorted(labels):
        ad = run.ads.get(labels[label])
        if ad is not None:
            out.append((label, ad))
    return out


def _markets(run: Run, finalists: list[tuple[str, Ad]]) -> list[str]:
    ms = [i for i in (run.brief.islands or []) if i]
    if not ms:
        ms = sorted({ad.island for _, ad in finalists})
    return ms


def _words(text: str, n: int = 60) -> str:
    w = (text or "").split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _visual(ad: Ad) -> str:
    g = ad.genome
    return _one_line(f"{g.visual_motif} ({g.emotion} mood)")


def export_finalists(run: Run, fmt: Literal["text", "csv"] = "text") -> str:
    finalists = _finalists(run)
    markets = _markets(run, finalists)
    brand = run.brief.brand

    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["label", "ad_id", "market", "headline", "script", "visual"])
        for label, ad in finalists:
            for m in markets:
                w.writerow([label, ad.id, m, _one_line(ad.headline), _one_line(_words(ad.script)), _visual(ad)])
        return buf.getvalue()

    panels = ", ".join(f"{PANELS.get(m, m + ' panel')} ({m})" for m in markets)
    labels = ", ".join(lbl for lbl, _ in finalists) or "(none)"
    lines = [
        f"Message test: {len(finalists)} ad concepts for {brand} ({run.brief.product}).",
        f"Please run this on these panels: {panels}. Substitute the closest available panel per market "
        f"and tell me which one you used.",
        f"Audience filter: adults 18-54 who bought coffee out in the last month. {_one_line(run.brief.audience_notes)}",
        "",
        "Show each concept on its own, in random order, without naming the other concepts.",
        "",
    ]
    for label, ad in finalists:
        lines += [
            f"CONCEPT {label}",
            f"Headline: {_one_line(ad.headline)}",
            f"Script: {_one_line(_words(ad.script))}",
            f"Visual (described, not shown): {_visual(ad)}",
            f"Call to action: {_one_line(ad.genome.cta)}",
            "",
        ]
    lines.append("For each concept, ask every twin:")
    for i, m in enumerate(CORE_METRICS, 1):
        lines.append(f"{i}. {METRIC_LABELS[m].format(brand=brand)} 1-5 (1 = not at all, 5 = very much)")
    lines += [
        f"{len(CORE_METRICS) + 1}. In one sentence, why?",
        "",
        f"Then ask: Which ONE of {labels} would most make you want to try it?",
        "",
        "Please return, in addition to the dashboard, a single table with exactly these columns "
        "(one row per concept per market, means on the 1-5 scale to 2 decimals):",
        "concept,market,base,appeal_mean,believability_mean,clarity_mean,brand_fit_mean,intent_mean,preferred_pct",
        "",
        "Then list the top 3 Decision Drivers per concept per market, each with one twin quote and the real "
        "interview line it was predicted from, formatted as:",
        '[concept | market] driver: <driver> | share: <x%> | quote: "<twin answer>" | source line: "<interview line>"',
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Import — tolerant parser
# --------------------------------------------------------------------------- #

MARKET_ALIASES = [
    ("united kingdom", "UK"), ("great britain", "UK"), ("britain", "UK"), ("england", "UK"), ("g.b.", "UK"),
    ("united states", "US"), ("america", "US"), ("usa", "US"), ("u.s.", "US"),
    ("japan", "Japan"), ("日本", "Japan"), ("turkey", "Turkey"), ("türkiye", "Turkey"),
]
MARKET_CODES = {"UK": "UK", "GB": "UK", "US": "US", "USA": "US", "JP": "Japan", "JPN": "Japan", "TR": "Turkey"}

METRIC_RX = [
    ("brand_fit", r"brand[\s_-]*fit|\bfit\b"),
    ("believability", r"believ|credib|trust"),
    ("clarity", r"clarity|\bclear|understand"),
    ("intent", r"intent|purchase|\bbuy|likel|consider"),
    ("preferred", r"prefer"),
    ("appeal", r"appeal|\blik(?:e|ing)\b|sentiment"),
]
SCALES = {"1-5": (1, 5), "1-7": (1, 7), "1-10": (1, 10), "0-10": (0, 10), "0-100": (0, 100),
          "pct": (0, 100), "0-1": (0, 1), "-100..100": (-100, 100)}


@dataclass
class _Score:
    ad_id: str
    market: Optional[str]
    metric: str
    raw: float
    scale: str
    base: Optional[int] = None
    inferred: bool = False

    @property
    def norm(self) -> float:
        lo, hi = SCALES.get(self.scale, (0, 1))
        return max(0.0, min(1.0, (self.raw - lo) / (hi - lo)))


@dataclass
class _Driver:
    ad_id: Optional[str]
    market: Optional[str]
    driver: str = ""
    share: Optional[str] = None
    quote: Optional[str] = None  # predicted twin answer (model output)
    source_line: Optional[str] = None  # real interview line


@dataclass
class _Acc:
    scores: list[_Score] = field(default_factory=list)
    drivers: list[_Driver] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return s.replace("–", "-").replace("—", "-").replace("−", "-").replace("<1%", "0.5%")


def _market(s: str) -> Optional[str]:
    if not s:
        return None
    low = s.lower()
    for k, v in MARKET_ALIASES:
        if re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", low):
            return v
    for code, v in MARKET_CODES.items():  # codes upper-case only ("US", not "us")
        if re.search(rf"(?<![A-Za-z]){code}(?![A-Za-z])", s):
            return v
    return None


def _metric(s: str) -> Optional[str]:
    for name, rx in METRIC_RX:
        if re.search(rx, s or "", re.I):
            return name
    return None


def _metric_span(s: str):
    best = None
    for name, rx in METRIC_RX:
        m = re.search(rx, s, re.I)
        if m and (best is None or m.start() < best[1].start()):
            best = (name, m)
    return best


def _value(s: str, hint: Optional[str] = None):
    """-> (value, scale, inferred) or None."""
    s = s or ""
    if m := re.search(r"(-?\d+(?:\.\d+)?)\s*(?:/|out of|of)\s*(5|7|10|100)\b", s):
        return float(m.group(1)), {"5": "1-5", "7": "1-7", "10": "0-10", "100": "0-100"}[m.group(2)], False
    if m := re.search(r"(\d+)\s+of\s+(\d+)", s):
        b = int(m.group(2))
        if b:
            return 100 * int(m.group(1)) / b, "pct", False
    if m := re.search(r"(-?\d+(?:\.\d+)?)\s*%", s):
        return float(m.group(1)), "pct", False
    if m := re.search(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?![\w.%])", s):
        v = float(m.group(1))
        if hint in SCALES:
            return v, hint, False
        if v < 0 or re.search(r"index|\bnet\b|reaction score", s, re.I):
            return v, "-100..100", True
        if re.search(r"\(1\s*-\s*5\)", s):
            return v, "1-5", False
        if re.search(r"7-point|\(1\s*-\s*7\)", s):
            return v, "1-7", False
        if re.search(r"\(0\s*-\s*10\)|\(1\s*-\s*10\)", s):
            return v, "0-10", False
        scale = "0-1" if v <= 1 else "1-5" if v <= 5 else "0-10" if v <= 10 else "0-100"
        return v, scale, True
    return None


class _Resolver:
    """Map labels / ad ids / headlines -> ad_id."""

    def __init__(self, run: Run):
        self.by_label: dict[str, str] = {}
        self.ads: list[Ad] = []
        for label, ad in _finalists(run):
            self.by_label[label.upper()] = ad.id
            self.ads.append(ad)
        self.ids = {ad.id for ad in self.ads}
        self.all_ids = set(run.ads)
        self.run = run

    def token(self, s: str) -> Optional[str]:
        """Resolve a whole cell value ("A", "Concept A", "ad_1234", headline)."""
        s = (s or "").strip().strip("\"'*")
        if not s:
            return None
        if s in self.all_ids:
            return s
        m = re.fullmatch(r"(?:concept|ad|option|variant)?\s*([A-Za-z])", s, re.I)
        if m and m.group(1).upper() in self.by_label:
            return self.by_label[m.group(1).upper()]
        return self.in_line(s) or self.headline(s)

    def in_line(self, line: str) -> Optional[str]:
        for aid in self.ids:
            if aid in line:
                return aid
        pats = [
            r"\b(?:concept|ad|option|variant)\s+([A-Z])\b",
            r"^\s*\[?([A-Z])\s*[:)\]|.,(-]",
            r"\[\s*([A-Z])\s*\|",
        ]
        for p in pats:
            m = re.search(p, line, re.I if p.startswith(r"\b(?:") else 0)
            if m and m.group(1).upper() in self.by_label:
                return self.by_label[m.group(1).upper()]
        return None

    def headline(self, s: str) -> Optional[str]:
        low = s.lower()
        best, best_r = None, 0.0
        for ad in self.ads:
            h = ad.headline.lower().strip()
            if len(h) >= 8 and h in low:
                return ad.id
            r = SequenceMatcher(None, h, low).ratio()
            if r > best_r:
                best, best_r = ad.id, r
        return best if best_r >= 0.85 else None


DRIVER_FIELD_RX = {
    "driver": r"driver\s*:\s*([^|]+)",
    "share": r"share\s*:?\s*([\d.]+\s*%?)",
    "quote": r"quote\s*:\s*[\"“]?([^\"”|]+)[\"”]?",
    "source_line": r"(?:source line|predicted from this line in the interview|interview line)\s*:?\s*\*?\s*[\"“]?([^\"”|]+)[\"”]?",
}


def _parse_driver_text(text: str, ad_id, market) -> _Driver:
    d = _Driver(ad_id, market)
    for f, rx in DRIVER_FIELD_RX.items():
        m = re.search(rx, text, re.I)
        if m:
            setattr(d, f, m.group(1).strip().strip("*").strip())
    if not d.driver and not d.quote and not d.source_line:
        q = re.search(r"[\"“]([^\"”]{3,})[\"”]", text)
        if q:
            d.quote = q.group(1).strip()
        else:
            d.driver = text.strip()[:200]
    return d


# ----------------------------- CSV / tables -------------------------------- #

CONCEPT_COLS = ("concept_id", "concept", "label", "ad_id", "ad", "id", "variant", "option")
MARKET_COLS = ("market", "country", "panel", "island", "region")


def _metric_from_col(col: str):
    """Column name -> (metric, scale_hint, is_top2) or None."""
    c = col.strip().lower()
    if c in CONCEPT_COLS or c in MARKET_COLS or c in ("base", "n", "segment", "note", "scale", "headline",
                                                      "script", "visual", "source", "question", "option"):
        return None
    hint = None
    if m := re.search(r"\((-?\d+)\s*-\s*(\d+)\)", c):
        hint = {"1-5": "1-5", "1-7": "1-7", "1-10": "1-10", "0-10": "0-10", "0-100": "0-100"}.get(
            f"{m.group(1)}-{m.group(2)}")
    top2 = bool(re.search(r"top[\s_-]?2|t2b", c))
    if top2 or c.endswith("_pct") or "%" in c:
        hint = "pct"
    elif c.endswith("_mean") or "mean" in c:
        hint = hint or "1-5"
    metric = _metric(c)
    if metric is None:
        return None
    if metric == "preferred" and hint is None:
        hint = "pct"
    return metric, hint, top2


def _rows_to_scores(rows: list[dict[str, str]], res: _Resolver, acc: _Acc, origin: str) -> None:
    if not rows:
        return
    hdr = [h for h in rows[0].keys() if h]
    low = {h: h.strip().lower() for h in hdr}
    concept_col = next((h for h in hdr if low[h] in CONCEPT_COLS), None)
    market_col = next((h for h in hdr if low[h] in MARKET_COLS), None)
    base_col = next((h for h in hdr if low[h] in ("base", "n")), None)
    lowset = set(low.values())

    # canonical long format: concept_id,market,metric,value,scale,base,segment,note
    if {"metric", "value"} <= lowset:
        mcol = next(h for h in hdr if low[h] == "metric")
        vcol = next(h for h in hdr if low[h] == "value")
        scol = next((h for h in hdr if low[h] == "scale"), None)
        ncol = next((h for h in hdr if low[h] == "note"), None)
        for r in rows:
            try:
                aid = res.token(r.get(concept_col, "") if concept_col else "")
                mkt = _market(r.get(market_col, "") or "") if market_col else None
                mname = (r.get(mcol) or "").strip()
                if mname.lower() in ("driver", "drivers", "decision driver"):
                    acc.drivers.append(_parse_driver_text(r.get(ncol, "") if ncol else "", aid, mkt))
                    continue
                if aid is None:
                    acc.warnings.append(f"{origin}: unknown concept in row {dict(r)}")
                    continue
                scale = (r.get(scol) or "").strip().lower() if scol else ""
                val = _value(r.get(vcol, ""), scale if scale in SCALES else None)
                if val is None:
                    acc.warnings.append(f"{origin}: no value in row {dict(r)}")
                    continue
                metric = _metric(mname) or re.sub(r"\W+", "_", mname.lower()).strip("_") or "unknown"
                if re.search(r"top[\s_-]?2", mname, re.I):
                    metric += "_top2"
                base = _int(r.get(base_col)) if base_col else None
                acc.scores.append(_Score(aid, mkt, metric, val[0], val[1], base, val[2]))
            except Exception as e:  # never fail the import
                acc.warnings.append(f"{origin}: could not parse row ({type(e).__name__})")
        return

    # Brox public tabulation CSV: source,question,option,count,pct,base
    if {"source", "question", "option", "pct"} <= lowset:
        for r in rows:
            text = f"{r.get('question', '')} {r.get('option', '')}"
            aid = res.in_line(text) or res.headline(text)
            metric = _metric(text)
            v = _value(f"{r.get('pct', '')}%")
            if aid and metric and v:
                acc.scores.append(_Score(aid, _market(text), metric + "_pct", v[0], "pct", _int(r.get("base"))))
            elif str(r.get("source", "")).startswith("finding"):
                acc.drivers.append(_Driver(aid, _market(text), driver=_norm_text(r.get("question", ""))[:200]))
            else:
                acc.warnings.append(f"{origin}: brox tabulation row not linked to a concept: {text.strip()[:80]}")
        return

    # wide format: one row per concept (x market), one column per metric
    metric_cols = {h: mc for h in hdr if (mc := _metric_from_col(h))}
    if not metric_cols or concept_col is None and market_col is None:
        # maybe rows are "metric" rows and columns are concepts (transposed)
        if _transposed(rows, hdr, res, acc, origin):
            return
        acc.warnings.append(f"{origin}: unrecognised table header {hdr}")
        return
    for r in rows:
        try:
            aid = res.token(r.get(concept_col, "")) if concept_col else None
            if aid is None:
                aid = res.in_line(" ".join(str(v) for v in r.values() if v))
            if aid is None:
                acc.warnings.append(f"{origin}: unknown concept in row {dict(r)}")
                continue
            mkt = _market(r.get(market_col, "") or "") if market_col else None
            base = _int(r.get(base_col)) if base_col else None
            for h, (metric, hint, top2) in metric_cols.items():
                cell = (r.get(h) or "").strip()
                if not cell or cell in ("-", "n/a", "NA"):
                    continue
                val = _value(cell, hint if not re.search(r"[%/]|of", cell) else None)
                if val is None:
                    acc.warnings.append(f"{origin}: could not read '{cell}' for {h}")
                    continue
                name = metric + ("_top2" if top2 else "")
                acc.scores.append(_Score(aid, mkt, name, val[0], val[1], base, val[2]))
        except Exception as e:
            acc.warnings.append(f"{origin}: could not parse row ({type(e).__name__})")


def _transposed(rows, hdr, res: _Resolver, acc: _Acc, origin: str) -> bool:
    """| metric | A | B | C | tables."""
    concept_cols = {h: res.token(h) for h in hdr[1:]}
    concept_cols = {h: a for h, a in concept_cols.items() if a}
    if not concept_cols:
        return False
    first = hdr[0]
    for r in rows:
        label = r.get(first, "") or ""
        metric = _metric(label)
        if not metric:
            continue
        mkt = _market(label)
        for h, aid in concept_cols.items():
            val = _value(r.get(h, "") or "")
            if val:
                acc.scores.append(_Score(aid, mkt, metric, val[0], val[1], None, val[2]))
    return True


def _int(s) -> Optional[int]:
    try:
        return int(float(str(s).strip()))
    except Exception:
        return None


def _try_csv(text: str, res: _Resolver, acc: _Acc) -> bool:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    head = lines[0]
    delim = "\t" if head.count("\t") >= 2 else ("," if head.count(",") >= 2 else (";" if head.count(";") >= 2 else None))
    if not delim:
        return False
    cols = [c.strip().lower() for c in next(csv.reader([head], delimiter=delim))]
    known = sum(1 for c in cols if c in CONCEPT_COLS or c in MARKET_COLS or c in ("metric", "value", "source")
                or _metric_from_col(c))
    if known < 2:
        return False
    rows = list(csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delim))
    _rows_to_scores(rows, res, acc, "csv")
    return True


def _md_table_rows(block: list[str]) -> list[dict[str, str]]:
    cells = []
    for ln in block:
        s = ln.strip().strip("|")
        parts = [c.strip() for c in s.split("|")]
        if all(re.fullmatch(r":?-{2,}:?", p) or not p for p in parts):
            continue  # separator
        cells.append(parts)
    if len(cells) < 2:
        return []
    hdr = [h.strip("* ") or f"col{i}" for i, h in enumerate(cells[0])]
    return [dict(zip(hdr, [c.strip("* ") for c in row])) for row in cells[1:]]


# ----------------------------- free text ----------------------------------- #

_DRIVER_LINE = re.compile(r"driver|predicted from|source line|interview line|because|\bwhy\b|^[\"“]", re.I)


def _free_text(lines: list[str], res: _Resolver, acc: _Acc) -> None:
    ctx_a: Optional[str] = None
    ctx_m: Optional[str] = None
    ctx_b: Optional[int] = None
    for raw in lines:
        try:
            line = re.sub(r"^[\s>*\-•#]+", "", _norm_text(raw)).replace("**", "").strip()
            if not line:
                continue
            a = res.in_line(line) or (res.headline(line) if len(line) > 12 else None)
            m = _market(line)
            if a:
                ctx_a = a
            if m:
                ctx_m = m
            if b := re.search(r"\b(?:base|n)\s*[:=]?\s*(\d+)", line, re.I):
                ctx_b = int(b.group(1))
            elif a or m:
                ctx_b = None

            if _DRIVER_LINE.search(line) and not re.search(r"\d+(?:\.\d+)?\s*(?:/|out of)\s*\d", line):
                low = line.lower()
                if ("predicted from" in low or "interview line" in low) and "driver" not in low \
                        and acc.drivers and acc.drivers[-1].source_line is None:
                    d = _parse_driver_text(line, ctx_a, ctx_m)
                    acc.drivers[-1].source_line = d.source_line or d.quote or line
                else:
                    acc.drivers.append(_parse_driver_text(line, ctx_a, ctx_m))
                continue

            found = _segment_scores(line, ctx_a, ctx_m, ctx_b, acc)
            if not found and re.search(r"\d", line) and not (a or m):
                acc.warnings.append(f"unparsed line: {raw.strip()[:120]}")
        except Exception as e:
            acc.warnings.append(f"unparsed line ({type(e).__name__}): {raw.strip()[:120]}")


def _segment_scores(line: str, ctx_a, ctx_m, ctx_b, acc: _Acc) -> bool:
    cleaned = re.sub(r"\(?\b(?:base|n)\s*[:=]?\s*\d+\)?", "", line, flags=re.I)
    segments = re.split(r"[;,|]\s*(?=[^\d])|\s{2,}", cleaned)
    found = False
    for seg in segments:
        hit = _metric_span(seg)
        if not hit:
            continue
        name, mm = hit
        val = _value(seg[mm.end():])
        if val is None:
            continue
        if ctx_a is None:
            acc.warnings.append(f"score without a concept label: {line[:120]}")
            return True
        acc.scores.append(_Score(ctx_a, ctx_m, name, val[0], val[1], ctx_b, val[2]))
        found = True
    return found


# ----------------------------- aggregate ----------------------------------- #


def _to_reactions(acc: _Acc, run: Run) -> list[Reaction]:
    label_of = {ad.id: lbl for lbl, ad in _finalists(run)}
    groups: dict[tuple[str, Optional[str]], list[_Score]] = {}
    for s in acc.scores:
        groups.setdefault((s.ad_id, s.market), []).append(s)

    reactions: list[Reaction] = []
    for (aid, mkt), scores in groups.items():
        metrics: dict[str, float] = {}
        for s in scores:
            metrics[s.metric] = round(s.norm, 4)  # last one wins
        inferred = sorted({s.metric for s in scores if s.inferred})
        core = [metrics[m] for m in CORE_METRICS if m in metrics]
        if not core:
            core = [v for k, v in metrics.items() if k.split("_top2")[0].split("_pct")[0] in CORE_METRICS]
        if not core:
            acc.warnings.append(f"{label_of.get(aid, aid)}/{mkt or 'all'}: no core metric (appeal, "
                                f"believability, clarity, brand_fit, intent); kept out of scoring")
            continue
        bases = [s.base for s in scores if s.base]
        if bases:
            metrics["base"] = float(bases[0])
        if inferred:
            acc.warnings.append(f"{label_of.get(aid, aid)}/{mkt or 'all'}: scale inferred for {', '.join(inferred)}")

        drv = [d for d in acc.drivers if d.ad_id == aid and (d.market == mkt or d.market is None or mkt is None)]
        quote, prov = None, "brox twins — scores imported by hand"
        persona = f"brox twins, {mkt} panel" if mkt else "brox twins"
        if bases:
            persona += f" (n={bases[0]})"
        real = next((d for d in drv if d.source_line), None)
        pred = next((d for d in drv if d.quote), None)
        if real:
            quote = real.source_line
            prov = (f"brox Decision Driver{f' “{real.driver}”' if real.driver else ''}"
                    f"{f' ({real.share})' if real.share else ''} — real interview line (imported by hand)")
            if real.quote:
                prov += f"; predicted twin answer: “{real.quote}”"
        elif pred:
            quote = pred.quote
            prov = (f"brox Decision Driver{f' “{pred.driver}”' if pred.driver else ''}"
                    f"{f' ({pred.share})' if pred.share else ''} — predicted twin answer, model output (imported by hand)")
        elif drv and drv[0].driver:
            quote = drv[0].driver
            prov = "brox Decision Driver — driver summary (imported by hand)"

        reactions.append(Reaction(
            ad_id=aid, judge=SOURCE_LABELS["brox_manual"], judge_kind="brox", island=mkt,
            score=round(sum(core) / len(core), 4), metrics=metrics, quote=quote, persona=persona,
            provenance=prov, simulated=False,
        ))
    return reactions


_TEST_MARK = re.compile(r"\b(TEST[ _-]?FIXTURE|SYNTHETIC)\b", re.I)


def parse_import(text: str, run: Run) -> tuple[list[Reaction], list[str]]:
    """Tolerant import of pasted brox results. Never raises; returns (reactions, warnings)."""
    acc = _Acc()
    try:
        if not isinstance(text, str) or not text.strip():
            return [], ["empty import"]
        res = _Resolver(run)
        if not res.ads:
            return [], ["run has no finalists; start finals before importing brox results"]
        text = _norm_text(text).replace("\r\n", "\n").replace("\r", "\n")
        is_test = bool(_TEST_MARK.search(text))
        if is_test:  # drop '# TEST FIXTURE ...' banner lines so CSV detection still works
            text = "\n".join(ln for ln in text.split("\n")
                              if not (ln.lstrip().startswith("#") and _TEST_MARK.search(ln)))

        if not _try_csv(text, res, acc):
            # split markdown tables from the rest
            free: list[str] = []
            block: list[str] = []
            for ln in text.split("\n"):
                if ln.strip().startswith("|") and ln.count("|") >= 3:
                    block.append(ln)
                    continue
                if block:
                    _rows_to_scores(_md_table_rows(block), res, acc, "table")
                    block = []
                free.append(ln)
            if block:
                _rows_to_scores(_md_table_rows(block), res, acc, "table")
            _free_text(free, res, acc)

        reactions = _to_reactions(acc, run)
        if reactions and is_test:
            # hand-written test/synthetic paste: never let it pass as real brox data
            for r in reactions:
                r.simulated = True
                r.judge = SOURCE_LABELS["brox_test"]  # never the "real-person twins" label
                r.provenance = "TEST FIXTURE — hand-written, NOT real brox data. " + (r.provenance or "")
            acc.warnings.append("paste is marked TEST FIXTURE/SYNTHETIC: reactions flagged simulated, not real brox data")
        if not reactions:
            acc.warnings.append("no scores recognised; expected e.g. CSV 'concept,market,appeal_mean,...' "
                                "or lines like 'A (UK): appeal 4.2/5, intent 3.8/5'")
        return reactions, acc.warnings
    except Exception as e:  # absolute last resort
        return [], acc.warnings + [f"import failed: {type(e).__name__}"]
