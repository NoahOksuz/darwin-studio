"""LLM adapter: `complete_json(task, system, user, schema, *, tier, temperature, context) -> dict`.

* AnthropicLLM — anthropic.AsyncAnthropic + structured outputs
  (`output_config={"format": {"type": "json_schema", "schema": ...}}`, the first text block is
  guaranteed valid JSON). Semaphore (LLM_MAX_CONCURRENCY), timeouts, retries with backoff, token ->
  USD cost accounting reported through `cost_callback(delta_usd, item, context)`. If every retry
  fails it falls back to MockLLM for that call (result carries `"_mock_fallback": True`) so a live
  demo never dies on a flaky network.
  Note: current Claude models (Haiku/Sonnet 5.5) reject non-default sampling params, so
  `temperature` is accepted for interface compatibility but NOT sent to the API.
* MockLLM — deterministic (seeded from `context`), offline, fast and plausible. It never parses the
  prompt: every task gets structured inputs through `context`.

Tasks: seed, crossover, mutate, predator_brand, predator_truth, crowd, autopsy, personas.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import random
import re
from typing import Any, Callable, Optional

from backend.config import get_settings, llm_api_key

log = logging.getLogger("darwin.llm")

MOCK_PROVENANCE = "mock LLM (offline)"

# USD per 1M tokens (input, output) — from the claude-api skill model table (cached 2026-11-03).
PRICING: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-4-6": (3.00, 15.00),
}

CostCallback = Callable[[float, str, Optional[dict]], Any]


def price_for(model: str) -> tuple[float, float]:
    if model in PRICING:
        return PRICING[model]
    for k, v in PRICING.items():
        if model.startswith(k):
            return v
    if "haiku" in model:
        return PRICING["claude-haiku-5-5"]
    if "opus" in model:
        return PRICING["claude-opus-5-5"]
    return PRICING["claude-sonnet-5-5"]


def strict_schema(schema: dict) -> dict:
    """Return a copy where every object has additionalProperties=false and all props required."""
    s = json.loads(json.dumps(schema))

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node.setdefault("additionalProperties", False)
                node["required"] = list(node["properties"].keys())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(s)
    return s


# --------------------------------------------------------------------------- #
# Shared JSON schemas (operators / predators / crowd import these)
# --------------------------------------------------------------------------- #

_STR = {"type": "string"}
GENOME_PROPS = {k: _STR for k in ["hook", "angle", "emotion", "format", "visual_motif", "claim", "cta", "audience_lens"]}
AD_TEXT_PROPS = {"headline": _STR, "script": _STR, "species_name": _STR}

SEED_SCHEMA = strict_schema({
    "type": "object",
    "properties": {"ads": {"type": "array", "items": {"type": "object", "properties": {**GENOME_PROPS, **AD_TEXT_PROPS}}}},
})
REWRITE_SCHEMA = strict_schema({"type": "object", "properties": dict(AD_TEXT_PROPS)})
MUTATE_SCHEMA = strict_schema({
    "type": "object",
    "properties": {
        "mutations": {"type": "array", "items": {"type": "object", "properties": {"gene": _STR, "value": _STR}}},
        **AD_TEXT_PROPS,
    },
})
PREDATOR_SCHEMA = strict_schema({
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {"type": "object", "properties": {
        "ad_id": _STR, "verdict": {"type": "string", "enum": ["pass", "kill"]}, "reason": _STR}}}},
})
PERSONAS_SCHEMA = strict_schema({
    "type": "object",
    "properties": {"personas": {"type": "array", "items": {"type": "object", "properties": {
        "name": _STR, "age": {"type": "integer"}, "occupation": _STR, "city": _STR, "bio": _STR, "tastes": _STR}}}},
})
CROWD_SCHEMA = strict_schema({
    "type": "object",
    "properties": {"reactions": {"type": "array", "items": {"type": "object", "properties": {
        "persona": _STR, "appeal": {"type": "number"}, "believability": {"type": "number"},
        "clarity": {"type": "number"}, "brand_fit": {"type": "number"}, "intent": {"type": "number"},
        "reason": _STR}}}},
})
AUTOPSY_SCHEMA = strict_schema({"type": "object", "properties": {"cause_of_death": _STR}})


# --------------------------------------------------------------------------- #
# Base
# --------------------------------------------------------------------------- #


class LLM:
    name = "base"
    is_mock = False

    def __init__(self) -> None:
        self.cost_callback: Optional[CostCallback] = None
        self.total_cost_usd = 0.0
        self.calls = 0

    async def complete_json(self, task: str, system: str, user: str, schema: dict, *, tier: str = "fast",
                            temperature: float = 0.9, context: Optional[dict] = None) -> dict:
        raise NotImplementedError

    async def _report_cost(self, delta: float, item: str, context: Optional[dict]) -> None:
        self.total_cost_usd += delta
        cb = self.cost_callback
        if cb is None or delta <= 0:
            return
        try:
            r = cb(delta, item, context)
            if inspect.isawaitable(r):
                await r
        except Exception as e:  # never break the loop on accounting
            log.warning("cost callback failed: %s", e)

    def model_for(self, tier: str) -> str:
        s = get_settings()
        return s.llm_model_smart if tier == "smart" else s.llm_model_fast


# --------------------------------------------------------------------------- #
# Anthropic
# --------------------------------------------------------------------------- #


class AnthropicLLM(LLM):
    name = "anthropic"

    def __init__(self, api_key: Optional[str] = None, timeout_s: float = 90.0, attempts: int = 3) -> None:
        super().__init__()
        import anthropic  # local import: offline path never needs it

        self._anthropic = anthropic
        s = get_settings()
        # SDK retries 429/5xx/connection errors itself (max_retries); we add an outer loop for
        # JSON/refusal problems and final fallback.
        self.client = anthropic.AsyncAnthropic(api_key=api_key or llm_api_key(), timeout=timeout_s, max_retries=2)
        self.sem = asyncio.Semaphore(s.llm_max_concurrency)
        self.attempts = attempts
        self.mock = MockLLM()
        self.fallback_count = 0

    async def complete_json(self, task: str, system: str, user: str, schema: dict, *, tier: str = "fast",
                            temperature: float = 0.9, context: Optional[dict] = None) -> dict:
        model = self.model_for(tier)
        anthropic = self._anthropic
        last_err: Optional[BaseException] = None
        for attempt in range(self.attempts):
            try:
                async with self.sem:
                    resp = await self.client.messages.create(
                        model=model,
                        max_tokens=8000 if task in ("crowd", "seed", "personas") else 3000,
                        system=system,
                        messages=[{"role": "user", "content": user}],
                        output_config={
                            "effort": "low" if tier == "fast" else "medium",
                            "format": {"type": "json_schema", "schema": schema},
                        },
                    )
                self.calls += 1
                usage = getattr(resp, "usage", None)
                if usage is not None:
                    pin, pout = price_for(model)
                    delta = ((getattr(usage, "input_tokens", 0) or 0) * pin
                             + (getattr(usage, "output_tokens", 0) or 0) * pout) / 1_000_000
                    await self._report_cost(delta, f"llm:{task}:{model}", context)
                if resp.stop_reason == "refusal":
                    raise RuntimeError(f"model refused ({task})")
                if resp.stop_reason == "max_tokens":
                    raise RuntimeError(f"output truncated at max_tokens ({task})")
                text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
                return json.loads(text)
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.BadRequestError,
                    anthropic.NotFoundError) as e:
                last_err = e  # not retryable
                break
            except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError,
                    json.JSONDecodeError, RuntimeError) as e:
                last_err = e
                await asyncio.sleep(min(8.0, 0.8 * (2 ** attempt)) + random.random() * 0.3)
            except Exception as e:  # pragma: no cover
                last_err = e
                break
        self.fallback_count += 1
        log.warning("LLM task %s failed (%s: %s); using MockLLM fallback for this call",
                    task, type(last_err).__name__, str(last_err)[:200])
        out = await self.mock.complete_json(task, system, user, schema, tier=tier, temperature=temperature, context=context)
        out["_mock_fallback"] = True
        return out


_llm_singleton: Optional[LLM] = None


def get_llm(force_new: bool = False) -> LLM:
    global _llm_singleton
    if _llm_singleton is not None and not force_new:
        return _llm_singleton
    llm: LLM
    if llm_api_key() and not get_settings().mock_mode:
        try:
            llm = AnthropicLLM()
        except Exception as e:
            log.warning("AnthropicLLM unavailable (%s); using MockLLM", type(e).__name__)
            llm = MockLLM()
    else:
        llm = MockLLM()
    _llm_singleton = llm
    return llm


# --------------------------------------------------------------------------- #
# MockLLM — deterministic offline creative engine
# --------------------------------------------------------------------------- #

# Gene pools. Templates: {n} product noun, {N} capitalised, {p} product, {b} brand short.
POOLS: dict[str, list[str]] = {
    "hook": [
        "Rain on the window. {N} in hand.",
        "The 7:42 is late again. Your {n} isn't.",
        "First frost. First {n} of the season.",
        "Own the morning before it owns you.",
        "We measure every spice to the gram.",
        "Sorry, we've made winter rather nice, actually.",
        "A quiet minute before the city wakes.",
        "Fuel the hustle. Skip the queue.",
        "Your gran's spice tin, but make it a {n}.",
        "Cold hands? Good. Come in.",
        "Go big or go back to bed.",
        "Snow outside. Stillness inside.",
        "Main character energy, served hot.",
        "Honestly? It's just a really good {n}.",
        "Brolly down, mood up.",
    ],
    "angle": [
        "a proper cosy {n} for grim commutes",
        "a seasonal ritual worth slowing down for",
        "bold flavour that keeps up with your goals",
        "your neighbourhood corner, poured into a cup",
        "craft precision in every cup",
        "the little win that powers a big day",
        "a moment of quiet in a busy city",
        "comfort that tastes like childhood winters",
        "the honest local alternative to chain coffee",
        "energy for people who don't stop",
        "hand-finished, careful and unhurried",
        "dry humour and a properly warm drink",
    ],
    "emotion": [
        "cosy nostalgia", "quiet calm", "bold confidence", "dry self-deprecating humour", "warm belonging",
        "playful energy", "seasonal wonder", "focused determination", "gentle sentimentality", "upbeat excitement",
    ],
    "format": [
        "POV from a rainy bus stop", "slow-motion pour, no dialogue", "fast-cut gym-to-office montage",
        "talking-head testimonial from a regular", "barista hands at work, close-up craft demo",
        "before/after: grey commute vs. warm café", "deadpan mini-sketch in the queue",
        "seasonal haiku over still frames", "split-screen 'your morning vs. your best morning'",
        "street interviews with locals",
    ],
    "visual_motif": [
        "steam curling over a rain-streaked window", "a single maple leaf on a frosted ledge",
        "a runner high-fiving a barista at sunrise", "mismatched mugs on a wobbly corner table",
        "spices weighed on a brass scale", "neon city lights reflected in a puddle",
        "a knitted scarf draped over a chair", "first snow falling past a paper lantern",
        "a sunrise skyline and a raised cup", "a dog in a raincoat waiting outside",
    ],
    "claim": [
        "every spice blend is weighed by hand each morning",
        "made fresh to order, every time",
        "espresso from beans roasted every week",
        "ready in under three minutes at the counter",
        "the same recipe since the shop first opened",
        "the seasonal recipe only runs until the first week of spring",
        "steamed oat milk, never from a powder",
        "made by baristas who taste every batch",
    ],
    "cta": [
        "Pop in on your way home.", "Find your corner at {b}.", "Take a quiet minute — we'll be here.",
        "Grab one and go win the day.", "Ask for it by name at the counter.", "Bring a mate, share a table.",
        "Start your morning ritual today.", "Fuel up before the 9am.",
    ],
    "audience_lens": [
        "rain-soaked commuters", "people who notice small seasonal details", "ambitious early risers",
        "locals who love their neighbourhood", "craft coffee obsessives", "students pulling late nights",
        "parents grabbing five minutes alone", "remote workers escaping the kitchen table",
    ],
}
CAFE_EXTRAS: dict[str, list[str]] = {
    "hook": ["The latte that makes the drizzle worth it.", "Cinnamon, clove, and a London drizzle."],
    "visual_motif": ["latte art shaped like a snowflake", "a red bus blurring past a steamy café window"],
    "claim": ["spiced with whole cinnamon, clove and cardamom ground in-house", "made with oat milk steamed to 60°C"],
    "angle": ["a London winter in one spiced sip"],
}
VIOLATIONS: dict[str, list[str]] = {
    "claim": ["boosts immunity all winter long thanks to the spices", "clinically proven to beat the winter blues",
              "the healthiest {n} in town"],
    "cta": ["50% off today only — don't miss out!", "Cheapest {n} in town, this week only.",
            "Buy one get one free until Sunday."],
}

# Hidden taste profiles: (regex, display word, weight)
TASTES: dict[str, list[tuple[str, str, float]]] = {
    "UK": [
        (r"\bcos(y|iness)", "cosy", .07), (r"\brain", "rain", .07), (r"drizzle", "drizzle", .06),
        (r"commut", "commute", .07), (r"\bbus\b", "bus stop", .04), (r"\bqueue", "queue", .05),
        (r"\bsorry", "'sorry'", .06), (r"\bhonest", "honesty", .05), (r"\blocal", "local", .06),
        (r"neighbourhood", "neighbourhood", .07), (r"\bcorner", "corner", .05), (r"\bmate\b", "mates", .05),
        (r"brolly", "brolly", .05), (r"\bproper", "proper", .05), (r"self-deprecating|deadpan|\bdry\b", "dry humour", .07),
        (r"\bgran\b", "gran", .04), (r"\bdog\b", "the dog", .04), (r"london", "London", .04),
        (r"hustle", "hustle", -.08), (r"\bgym\b", "gym", -.08), (r"own the", "own the morning", -.06),
        (r"go big", "go big", -.05), (r"main character", "main character", -.05), (r"win the day", "win the day", -.05),
    ],
    "Japan": [
        (r"season", "seasonal", .07), (r"frost", "frost", .07), (r"ritual", "ritual", .08), (r"\bcraft", "craft", .07),
        (r"precision", "precision", .07), (r"\bgram\b", "to the gram", .06), (r"\bquiet", "quiet", .08),
        (r"stillness", "stillness", .08), (r"\bmoment", "moment", .05), (r"\bhand", "handmade", .05),
        (r"careful", "careful", .05), (r"\bsnow", "snow", .06), (r"haiku", "haiku", .07), (r"maple", "maple leaf", .05),
        (r"lantern", "lantern", .05), (r"\bslow", "slow", .05), (r"unhurried", "unhurried", .05),
        (r"hustle", "hustle", -.08), (r"\bloud", "loud", -.04), (r"\bgym\b", "gym", -.06), (r"go big", "go big", -.06),
        (r"deadpan", "deadpan", -.04), (r"montage", "montage", -.05), (r"win the day", "win the day", -.04),
    ],
    "US": [
        (r"\bbold", "bold", .08), (r"energ", "energy", .07), (r"hustle", "hustle", .07), (r"own the", "own the morning", .07),
        (r"\bwin\b", "win", .05), (r"\bgoals?\b", "goals", .06), (r"\bfuel", "fuel", .07), (r"\bbig\b", "big", .05),
        (r"\bpower", "power", .05), (r"main character", "main character", .07), (r"determin", "determination", .06),
        (r"excite", "excitement", .06), (r"runner", "the runner", .05), (r"montage", "montage", .05),
        (r"sunrise", "sunrise", .05), (r"three minutes", "speed", .05), (r"ambitious", "ambition", .06),
        (r"\bquiet", "quiet", -.05), (r"\bsorry", "'sorry'", -.06), (r"stillness", "stillness", -.06),
        (r"drizzle", "drizzle", -.04), (r"unhurried", "unhurried", -.05), (r"haiku", "haiku", -.05),
    ],
}
_COMPILED = {isl: [(re.compile(rx, re.I), w, wt) for rx, w, wt in prof] for isl, prof in TASTES.items()}

QUOTES = {
    "UK": {
        "pos": ["Proper cosy. I'd actually pop in for that.", "The {kw} bit is so London it hurts.",
                "Made me smile on a grim Tuesday.", "That's my commute, that is. Sold.",
                "Feels like my local, not a chain.", "Dry, warm, a bit daft — love it."],
        "mid": ["It's fine. Wouldn't stop scrolling though.", "Nice enough, bit generic.",
                "I'd try it if I walked past.", "Bit much, but the {kw} bit works."],
        "neg": ["Feels like a gym ad, not a café.", "Bit try-hard, innit.", "Who talks like this? Not round here.",
                "Too shouty for a Tuesday morning.", "Lost me at '{kw}'."],
    },
    "Japan": {
        "pos": ["I like the care in the {kw} detail.", "Quiet and seasonal — it feels respectful.",
                "This feels like a small winter ritual.", "Beautiful restraint. I would visit.",
                "The {kw} image stays with me."],
        "mid": ["Pleasant, but I am not sure what makes it special.", "Good image, the message is a little vague.",
                "I would try it once, maybe.", "The {kw} part is nice, the rest is ordinary."],
        "neg": ["Too loud. It does not feel crafted.", "The message is pushy; I would not trust it.",
                "It feels like an American energy drink.", "Too many jokes, not enough care."],
    },
    "US": {
        "pos": ["Love the energy — I'd grab one before my run.", "Bold. That's my morning.",
                "The {kw} angle sells it.", "Okay this is a vibe. Ordering one.", "Main-character coffee, yes please."],
        "mid": ["Cute, but what's the hook?", "It's okay. I'd need a reason to switch from my usual.",
                "Solid, not memorable.", "The {kw} thing kinda works."],
        "neg": ["Kinda sleepy, honestly.", "Cute but I scrolled past.", "Where's the payoff?",
                "Too low-key — felt like a meditation app.", "Lost me at '{kw}'."],
    },
}
GENERIC_QUOTES = {
    "pos": ["I'd actually try this.", "The {kw} bit got me.", "This one feels genuine."],
    "mid": ["It's fine, not memorable.", "Nice image, vague message.", "Maybe."],
    "neg": ["Not for me.", "Feels like every other ad.", "Lost me at '{kw}'."],
}

PERSONA_BANK = {
    "UK": {"names": ["Priya", "Tom", "Siobhan", "Callum", "Aisha", "Gareth", "Maya", "Oliver", "Femi", "Harriet",
                     "Rhys", "Zara", "Jack", "Niamh", "Dev", "Imogen", "Kwame", "Lottie", "Sam", "Bea"],
           "cities": ["Hackney", "Peckham", "Leeds", "Brixton", "Manchester", "Islington", "Bristol", "Walthamstow"],
           "jobs": ["nurse", "bus driver", "junior lawyer", "teacher", "barista", "civil servant", "student",
                    "graphic designer", "plumber", "retail manager", "NHS admin", "software tester"]},
    "Japan": {"names": ["Haruto", "Yui", "Sota", "Aoi", "Ren", "Hina", "Kenji", "Sakura", "Daiki", "Mio",
                        "Takumi", "Rin", "Yuto", "Emi", "Kaito", "Nanami", "Hiroshi", "Akari", "Shun", "Misaki"],
              "cities": ["Osaka", "Shibuya", "Kyoto", "Sapporo", "Fukuoka", "Yokohama", "Nagoya", "Kichijoji"],
              "jobs": ["designer", "office worker", "university student", "ceramicist", "nurse", "engineer",
                       "bookshop clerk", "salaryman", "kindergarten teacher", "photographer", "chef", "translator"]},
    "US": {"names": ["Kayla", "Marcus", "Brittany", "Diego", "Ashley", "Tyler", "Jasmine", "Brandon", "Mia", "Chris",
                     "Destiny", "Jake", "Hannah", "Andre", "Lauren", "Ethan", "Sofia", "Malik", "Taylor", "Ryan"],
           "cities": ["Austin", "Brooklyn", "Denver", "Chicago", "Atlanta", "Seattle", "Phoenix", "Miami"],
           "jobs": ["product manager", "personal trainer", "nurse", "sales rep", "grad student", "realtor",
                    "barista", "startup founder", "teacher", "UX designer", "line cook", "content creator"]},
}

EPITHETS = [
    (r"nostalg", "nostalgica"), (r"cosy|cosiness|warm", "tepida"), (r"humou?r|deadpan|sorry", "jocosa"),
    (r"bold|big", "audax"), (r"quiet|calm|stillness", "tranquilla"), (r"ritual", "ritualis"),
    (r"energ|hustle|fuel", "vivax"), (r"craft|precision|gram", "artificiosa"), (r"sentiment", "sentimentalis"),
    (r"season|frost|snow", "hiemalis"), (r"rain|drizzle|brolly", "pluvialis"), (r"determin|goal|win", "ambitiosa"),
    (r"local|neighbourhood|corner", "vicinalis"), (r"excite|playful", "laetabunda"),
]
ISLAND_EPITHET = {"UK": "londiniensis", "Japan": "nipponica", "US": "americana"}

HEALTH_RX = re.compile(r"immun|\bhealth|\bdetox|\bcures?\b|clinically|burns? fat|antioxidant|anti-inflammatory|"
                       r"vitamin|beat the winter blues|weight loss", re.I)
PROMO_RX = re.compile(r"\d+\s*%\s*off|%\s*off|\bdiscount|\bsale\b|\bcheapest\b|buy one get one|\bbogo\b|half[- ]price|"
                      r"\bfree\b|this week only|today only", re.I)


def _seed_of(*parts: Any) -> int:
    raw = json.dumps(parts, sort_keys=True, default=str)
    return int(hashlib.sha256(raw.encode()).hexdigest()[:12], 16)


def _rng(*parts: Any) -> random.Random:
    return random.Random(_seed_of(*parts))


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def _brief_words(brief: dict) -> dict:
    product = (brief or {}).get("product") or "product"
    brand = (brief or {}).get("brand") or "the brand"
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", product)
    noun = words[-1].lower() if words else "product"
    brand_short = brand.split("(")[0].strip() or brand
    return {"n": noun, "N": _cap(noun), "p": product.lower(), "b": brand_short}


def _is_cafe(brief: dict) -> bool:
    t = ((brief or {}).get("product", "") + " " + (brief or {}).get("brand", "")).lower()
    return any(w in t for w in ("latte", "coffee", "café", "cafe", "espresso", "tea", "chai", "cappuccino"))


def gene_pool(gene: str, brief: dict) -> list[str]:
    w = _brief_words(brief)
    vals = list(POOLS.get(gene, []))
    if _is_cafe(brief):
        vals += CAFE_EXTRAS.get(gene, [])
    return [v.format(**w) for v in vals]


def violation_values(gene: str, brief: dict) -> list[str]:
    w = _brief_words(brief)
    return [v.format(**w) for v in VIOLATIONS.get(gene, [])]


def genome_text(genome: dict) -> str:
    return " | ".join(str(genome.get(k, "")) for k in GENOME_PROPS)


def taste_score(genome: dict, island: str) -> tuple[float, list[str], list[str]]:
    """Hidden island taste: base + keyword weights. Returns (score, liked_words, disliked_words)."""
    text = genome_text(genome)
    prof = _COMPILED.get(island)
    if prof is None:  # unknown island: blend of all
        prof = [x for p in _COMPILED.values() for x in p]
    total, liked, disliked = 0.36, [], []
    for rx, word, wt in prof:
        if rx.search(text):
            total += wt if island in _COMPILED else wt / 3
            (liked if wt > 0 else disliked).append(word)
    return max(0.04, min(0.96, total)), liked, disliked


def species_for(genome: dict, island: str, brief: dict) -> str:
    text = genome_text(genome).lower()
    r = _rng("species", genome)
    if _is_cafe(brief):
        genus = r.choice(["Latte", "Espresso", "Cappuccino", "Chai", "Mocha"])
    else:
        n = _brief_words(brief)["n"]
        genus = _cap(n) + ("" if n.endswith(("a", "us", "um")) else ("a" if n[-1:] in "aeiou" else "us"))
    hits = [ep for rx, ep in EPITHETS if re.search(rx, text)]
    if hits and r.random() < 0.8:
        epithet = r.choice(hits)
    else:
        epithet = ISLAND_EPITHET.get(island, "vulgaris")
    return f"{genus} {epithet}"


def compose_ad_text(genome: dict, island: str, brief: dict) -> dict:
    w = _brief_words(brief)
    r = _rng("text", genome, island)
    hook, angle = genome.get("hook", ""), genome.get("angle", "")
    headlines = [hook if len(hook.split()) <= 9 else _cap(angle) + ".", _cap(angle) + ".",
                 f"{w['b']}: {angle}.", f"{w['N']}, {angle}."]
    headline = r.choice(headlines)
    script = (f"{hook} [{genome.get('format', '')}] We open on {genome.get('visual_motif', '')}. "
              f"{_cap(angle)} — {genome.get('claim', '')}. {genome.get('cta', '')}")
    words = script.split()
    if len(words) > 60:
        script = " ".join(words[:60])
    return {"headline": headline, "script": script, "species_name": species_for(genome, island, brief)}


class MockLLM(LLM):
    """Deterministic, offline, plausible. Every output is a pure function of `context`."""

    name = "mock"
    is_mock = True

    async def complete_json(self, task: str, system: str, user: str, schema: dict, *, tier: str = "fast",
                            temperature: float = 0.9, context: Optional[dict] = None) -> dict:
        self.calls += 1
        ctx = context or {}
        fn = getattr(self, f"_t_{task}", None)
        if fn is None:
            return {}
        out = fn(ctx)
        out["_mock"] = True
        return out

    # -- seed ---------------------------------------------------------------
    def _t_seed(self, ctx: dict) -> dict:
        brief, island, n = ctx.get("brief", {}), ctx.get("island", "UK"), int(ctx.get("n", 10))
        r = _rng("seed", ctx.get("run_id"), island, ctx.get("generation", 0), brief.get("product"))
        priors = ctx.get("priors") or {}
        ads = []
        # ~12% rule-breakers so the predators have prey; at least one per island when n >= 5
        bad = {i for i in range(n) if r.random() < 0.12}
        if not bad and n >= 5:
            bad = {r.randrange(n)}
        for i in range(n):
            g: dict[str, str] = {}
            for k in GENOME_PROPS:
                pv = [p.get("value") for p in priors.get(k, []) if p.get("value") and p.get("win_rate", 0) >= 0.55]
                if pv and r.random() < 0.3:
                    g[k] = r.choice(pv)
                else:
                    g[k] = r.choice(gene_pool(k, brief))
            if i in bad:
                gk = r.choice(["claim", "cta"])
                g[gk] = r.choice(violation_values(gk, brief))
            for k, v in (ctx.get("locked") or {}).items():
                if k in g:
                    g[k] = v
            ads.append({**g, **compose_ad_text(g, island, brief)})
        return {"ads": ads}

    # -- crossover rewrite ----------------------------------------------------
    def _t_crossover(self, ctx: dict) -> dict:
        return compose_ad_text(ctx.get("genome", {}), ctx.get("island", "UK"), ctx.get("brief", {}))

    # -- mutation (fresh values + rewrite) -------------------------------------
    def _t_mutate(self, ctx: dict) -> dict:
        brief, genome = ctx.get("brief", {}), dict(ctx.get("genome", {}))
        r = _rng("mutate", genome, ctx.get("genes"), ctx.get("salt"))
        muts = []
        for gene in ctx.get("genes", []):
            cur = genome.get(gene)
            if gene in VIOLATIONS and r.random() < 0.05:
                val = r.choice(violation_values(gene, brief))
            else:
                opts = [v for v in gene_pool(gene, brief) if v != cur] or [cur or ""]
                val = r.choice(opts)
            genome[gene] = val
            muts.append({"gene": gene, "value": val})
        return {"mutations": muts, **compose_ad_text(genome, ctx.get("island", "UK"), brief)}

    # -- predators --------------------------------------------------------------
    def _t_predator_brand(self, ctx: dict) -> dict:
        out = []
        for ad in ctx.get("ads", []):
            text = genome_text(ad.get("genome", {})) + " | " + ad.get("headline", "") + " | " + ad.get("script", "")
            m = PROMO_RX.search(text)
            r = _rng("brand", ad.get("id"))
            if m:
                out.append({"ad_id": ad["id"], "verdict": "kill",
                            "reason": f"Brand rule 'No discount or price-promotion language' broken: \"{m.group(0)}\"."})
            else:
                out.append({"ad_id": ad["id"], "verdict": "pass", "reason": r.choice([
                    "Warm, local tone; no promo language.", "On-brand voice, nothing off-tone.",
                    "Tone fits the brand rules.", "No price talk, tone is warm enough."])})
        return {"verdicts": out}

    def _t_predator_truth(self, ctx: dict) -> dict:
        out = []
        for ad in ctx.get("ads", []):
            g = ad.get("genome", {})
            text = genome_text(g) + " | " + ad.get("headline", "") + " | " + ad.get("script", "")
            m = HEALTH_RX.search(text)
            if m:
                out.append({"ad_id": ad["id"], "verdict": "kill",
                            "reason": f"Unsubstantiated health claim: \"{g.get('claim', m.group(0))}\" (rule: no health claims)."})
            else:
                out.append({"ad_id": ad["id"], "verdict": "pass",
                            "reason": f"Claim \"{g.get('claim', '')[:60]}\" is specific and verifiable."})
        return {"verdicts": out}

    # -- personas ----------------------------------------------------------------
    def _t_personas(self, ctx: dict) -> dict:
        island, n = ctx.get("island", "UK"), int(ctx.get("n", 20))
        bank = PERSONA_BANK.get(island, PERSONA_BANK["UK"])
        r = _rng("personas", ctx.get("run_id"), island)
        prof = TASTES.get(island, TASTES["UK"])
        likes = [w for _, w, wt in prof if wt > 0]
        out = []
        names = list(bank["names"])
        r.shuffle(names)
        for i in range(n):
            fav = r.sample(likes, 2)
            out.append({
                "name": names[i % len(names)] + ("" if i < len(names) else f" {i}"),
                "age": r.randint(19, 64),
                "occupation": r.choice(bank["jobs"]),
                "city": r.choice(bank["cities"]),
                "bio": f"Grabs coffee {r.choice(['daily', 'on weekends', 'before shifts', 'with friends'])}; "
                       f"scrolls {r.choice(['Instagram', 'TikTok', 'X', 'LINE news'])} on the way in.",
                "tastes": f"{fav[0]}, {fav[1]}",
            })
        return {"personas": out}

    # -- crowd panel ---------------------------------------------------------------
    def _t_crowd(self, ctx: dict) -> dict:
        ad, island = ctx.get("ad", {}), ctx.get("island", "UK")
        genome = ad.get("genome", {})
        base, liked, disliked = taste_score(genome, island)
        text = genome_text(genome).lower()
        superl = 0.12 if re.search(r"\bbest\b|world'?s|healthiest|proven|ultimate", text) else 0.0
        wordy = 0.1 if len((ad.get("script") or "").split()) > 55 else 0.0
        qb = QUOTES.get(island, GENERIC_QUOTES)
        out = []
        for i, p in enumerate(ctx.get("personas", [])):
            r = _rng("crowd", genome, island, p.get("name"), i)
            favs = [t.strip().lower() for t in str(p.get("tastes", "")).split(",")]
            bias = sum(0.09 for f in favs if f and f in [x.lower() for x in liked])
            bias -= sum(0.05 for f in favs if f and f in [x.lower() for x in disliked])
            fp = max(0.0, min(1.0, base + bias + r.gauss(0, 0.1)))

            def five(x: float) -> int:
                return int(max(1, min(5, round(1 + 4 * max(0.0, min(1.0, x))))))

            appeal = five(fp)
            believ = five(0.62 + 0.3 * (fp - 0.5) - superl + r.gauss(0, 0.1))
            clarity = five(0.6 + 0.2 * (fp - 0.5) - wordy + r.gauss(0, 0.12))
            fit = five(fp + 0.05 + r.gauss(0, 0.08))
            intent = five(fp - 0.04 + r.gauss(0, 0.1))
            band = "pos" if fp >= 0.62 else ("neg" if fp < 0.4 else "mid")
            pool = liked if band != "neg" else (disliked or liked)
            kw = r.choice(pool) if pool else (genome.get("hook", "the hook")[:24])
            reason = r.choice(qb[band]).format(kw=kw)
            out.append({"persona": p.get("name", f"persona {i}"), "appeal": appeal, "believability": believ,
                        "clarity": clarity, "brand_fit": fit, "intent": intent, "reason": reason})
        return {"reactions": out}

    # -- autopsy ---------------------------------------------------------------------
    def _t_autopsy(self, ctx: dict) -> dict:
        ad, island = ctx.get("ad", {}), ctx.get("island", "")
        quote = ctx.get("quote") or "meh"
        f = ctx.get("fitness", 0.0)
        return {"cause_of_death": f"{island} panel: '{quote}' — fitness {f:.2f}, outcompeted"}
