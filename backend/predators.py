"""Predators: brand-safety + truth/claims LLM agents, run in parallel over batches of ads.

screen(ads, brief, llm) -> list[(ad_id, predator, verdict, reason)]  (two verdicts per ad)
A deterministic banned-claims check backs up the LLM: a banned term found in the ad always kills,
whatever the model said (belt and braces for live demos).
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Optional

from backend.llm import LLM, PREDATOR_SCHEMA
from backend.models import GENE_KEYS, Ad, Brief

BATCH = 8
MOCK_FALLBACK_TAG = "[mock fallback] "  # prefix on reasons produced by MockLLM after a failed real call

BRAND_SYSTEM = """You are the BRAND-SAFETY predator in an evolutionary ad studio. For each ad, decide "kill" if it
breaks any brand rule (tone, discount or price-promotion language, anything off-brand or offensive),
otherwise "pass". Give a one-line, specific reason that quotes the offending words when killing."""

TRUTH_SYSTEM = """You are the TRUTH/CLAIMS predator in an evolutionary ad studio. For each ad, decide "kill" if it
makes a health claim, an unverifiable superlative, a banned claim, or any claim the brand could not substantiate;
otherwise "pass". Give a one-line, specific reason that quotes the claim."""

Verdict = tuple[str, str, str, str]


def _term_rx(term: str) -> re.Pattern:
    pre = r"(?<![\w-])" if term[:1].isalnum() else ""
    post = r"(?![\w-])" if term[-1:].isalnum() else ""
    return re.compile(pre + re.escape(term) + post, re.I)


def ad_text(ad: Ad) -> str:
    return " | ".join([*(ad.genome.get(k) for k in GENE_KEYS), ad.headline, ad.script])


_URL_RX = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|io|shop|store|example)\b)", re.I)


def hard_rule_hits(ad: Ad, brief: Brief) -> list[tuple[str, str]]:
    """[(predator, banned_term)] for banned terms literally present in the ad (plus any URL/web
    address: our ads never send people to a website, so one is a sign of injected scrape text)."""
    hits = []
    text = ad_text(ad)
    m = _URL_RX.search(text)
    if m:
        hits.append(("predator_brand", m.group(0)))
    for term in brief.banned_claims or []:
        term = (term or "").strip()
        if term and _term_rx(term).search(text):
            pred = "predator_truth" if re.search(r"health|immun|cure|detox|vitamin", term, re.I) else "predator_brand"
            hits.append((pred, term))
    return hits


def _ad_payload(ad: Ad) -> dict:
    return {"id": ad.id, "genome": ad.genome.model_dump(), "headline": ad.headline, "script": ad.script}


async def _run_predator(kind: str, batch: list[Ad], brief: Brief, llm: LLM, context: Optional[dict]) -> dict[str, tuple[str, str]]:
    system = BRAND_SYSTEM if kind == "predator_brand" else TRUTH_SYSTEM
    user = json.dumps({"brand": brief.brand, "product": brief.product, "brand_rules": brief.brand_rules,
                       "banned_claims": brief.banned_claims, "ads": [_ad_payload(a) for a in batch]},
                      ensure_ascii=False, indent=1)
    ctx = {**(context or {}), "brief": brief.model_dump(), "ads": [_ad_payload(a) for a in batch]}
    try:
        out = await llm.complete_json(kind, system, user, PREDATOR_SCHEMA, tier="fast", temperature=0.2, context=ctx)
    except Exception as e:  # predator failure = pass (never kill without a reason)
        return {a.id: ("pass", f"predator unavailable ({type(e).__name__}); default pass") for a in batch}
    res: dict[str, tuple[str, str]] = {}
    tag = MOCK_FALLBACK_TAG if out.get("_mock_fallback") else ""
    for v in out.get("verdicts") or []:
        aid = v.get("ad_id")
        if aid in {a.id for a in batch}:
            verdict = "kill" if str(v.get("verdict", "")).lower() == "kill" else "pass"
            if tag and verdict == "pass":
                # the real agent never looked at it: say so instead of presenting a templated judgement
                res[aid] = ("pass", tag + "unscreened — LLM predator unavailable; only the banned-terms rule applied")
                continue
            res[aid] = (verdict, tag + (str(v.get("reason") or "").strip() or ("killed" if verdict == "kill" else "ok")))
    for a in batch:
        res.setdefault(a.id, ("pass", "no verdict returned; default pass"))
    return res


async def screen(ads: list[Ad], brief: Brief, llm: LLM, context: Optional[dict] = None) -> list[Verdict]:
    batches = [ads[i:i + BATCH] for i in range(0, len(ads), BATCH)]
    kinds = ["predator_brand", "predator_truth"]
    jobs = [_run_predator(k, b, brief, llm, context) for b in batches for k in kinds]
    results = await asyncio.gather(*jobs)
    merged: dict[str, dict[str, tuple[str, str]]] = {k: {} for k in kinds}
    i = 0
    for _b in batches:
        for k in kinds:
            merged[k].update(results[i])
            i += 1
    out: list[Verdict] = []
    for ad in ads:
        hits = hard_rule_hits(ad, brief)
        for k in kinds:
            verdict, reason = merged[k].get(ad.id, ("pass", "not screened"))
            if verdict == "pass":
                for pred, term in hits:
                    if pred == k:
                        verdict, reason = "kill", f"Contains banned claim '{term}' (brief rule)."
                        break
            out.append((ad.id, k, verdict, reason))
    return out
