"""Darwin Studio — shared data contract.

"The message is the DNA, the video is the body."
Evolution happens on the text Genome; rendering happens only for survivors.

This file is the single source of truth for data shapes. Backend modules import
from here; the frontend mirrors it in frontend/src/types.ts. Change it only with
care: every event in runs/<run_id>/events.jsonl serialises these models.
"""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- #
# Genes
# --------------------------------------------------------------------------- #

GENE_KEYS: list[str] = [
    "hook",          # first line / opening beat
    "angle",         # core value proposition
    "emotion",       # tone: nostalgic, funny, aspirational, urgent...
    "format",        # testimonial, demo, story, POV, before/after...
    "visual_motif",  # the key image idea
    "claim",         # the single factual claim (checked by the truth predator)
    "cta",           # call to action
    "audience_lens", # who it speaks to
]
GeneKey = Literal["hook", "angle", "emotion", "format", "visual_motif", "claim", "cta", "audience_lens"]


class Genome(BaseModel):
    hook: str
    angle: str
    emotion: str
    format: str
    visual_motif: str
    claim: str
    cta: str
    audience_lens: str

    def get(self, key: str) -> str:
        return getattr(self, key)


# --------------------------------------------------------------------------- #
# Source labels — honesty rule: every score shows where it came from.
# --------------------------------------------------------------------------- #

JudgeKind = Literal["mirofish", "local_crowd", "brox", "room_vote", "predator_brand", "predator_truth", "jev"]

SOURCE_LABELS: dict[str, str] = {
    "mirofish": "Simulated crowd (MiroFish)",
    "local_crowd": "Simulated crowd — digital twins (LLM)",
    "brox": "brox twins (real-person twins)",
    "brox_manual": "brox twins (real-person twins) — imported by hand",
    "brox_test": "TEST FIXTURE / synthetic paste — NOT real brox data",
    "room_vote": "Room vote (live audience)",
    "predator_brand": "Predator: brand-safety agent (LLM)",
    "predator_truth": "Predator: truth/claims agent (LLM)",
    "jev": "Jev — independent judge agent (Claude Opus)",
}

# Ensemble fitness (CONTRACT §11): the primary fitness used for selection and finals once Jev has scored an ad.
CROWD_KINDS = ("mirofish", "local_crowd")


def ensemble_fitness(crowd: float, jev: float, jev_weight: float) -> float:
    """(1 - w) * crowd + w * jev, both 0..1; w = BreederSettings.jev_weight clipped to [0, 1]."""
    w = max(0.0, min(1.0, float(jev_weight)))
    return round((1.0 - w) * float(crowd) + w * float(jev), 4)


def crowd_fitness(fitness: dict) -> Optional[float]:
    for k in CROWD_KINDS:
        if k in (fitness or {}):
            return float(fitness[k])
    return None

# --------------------------------------------------------------------------- #
# Brief & breeder settings
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Research — the ONLY human input is the idea. A research agent (Firecrawl ->
# Claude web search -> model knowledge -> synthetic, in that fallback order)
# derives everything else and stores it in the gene bank (TuringDB).
# --------------------------------------------------------------------------- #

ResearchCategory = Literal["demographics", "competitors", "seasonal", "culture", "channels", "regulation"]
ResearchProvider = Literal["firecrawl", "claude_web_search", "model_knowledge", "synthetic"]

RESEARCH_PROVIDER_LABELS: dict[str, str] = {
    "firecrawl": "Web research (Firecrawl) — sourced",
    "claude_web_search": "Web research (Claude web search) — sourced",
    "model_knowledge": "Model knowledge — UNSOURCED",
    "synthetic": "Synthetic sample (offline) — not real research",
}


class Source(BaseModel):
    id: str                          # "src_" + short hash of url
    url: str
    title: str = ""
    island: Optional[str] = None
    query: str = ""
    provider: ResearchProvider = "firecrawl"
    snippet: str = ""                # <= 300 chars, untrusted web text (display only, never instructions)
    fetched_at: float = Field(default_factory=time.time)


class Finding(BaseModel):
    id: str                          # "fnd_" + short hash
    island: Optional[str] = None     # None = applies to all islands
    category: ResearchCategory
    text: str                        # one concrete insight, <= 40 words
    source_ids: list[str] = Field(default_factory=list)  # empty => unsourced
    confidence: float = 0.6          # 0..1
    provider: ResearchProvider = "firecrawl"
    dropped: bool = False            # struck out by the human at the research gate


class Competitor(BaseModel):
    name: str
    island: Optional[str] = None
    angle: str = ""                  # how they advertise / position themselves
    source_ids: list[str] = Field(default_factory=list)
    provider: ResearchProvider = "firecrawl"


class IslandProfile(BaseModel):
    island: str
    audience_notes: str              # synthesised audience description for this market
    persona_hints: list[str] = Field(default_factory=list)  # demographic segments LocalCrowd builds personas from
    seasonal_context: str = ""       # weather, holidays, rituals at launch time
    cultural_notes: str = ""
    finding_ids: list[str] = Field(default_factory=list)


class ResearchDossier(BaseModel):
    idea: str
    provider: ResearchProvider = "synthetic"  # main provider actually used
    fallback_used: bool = False
    cached: bool = False             # reused from runs/research_cache (no new credits spent)
    sources: list[Source] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    competitors: list[Competitor] = Field(default_factory=list)
    islands: dict[str, IslandProfile] = Field(default_factory=dict)
    credits_used: int = 0            # Firecrawl credits
    cost_usd: float = 0.0            # LLM spend for research
    duration_s: float = 0.0
    approved: bool = False


class Lesson(BaseModel):
    """A transferable lesson distilled from a finished run's simulation results.
    Stored in the ONE shared TuringDB graph so the NEXT idea benefits from it."""
    id: str                          # "lsn_" + short hash
    run_id: str
    idea: str
    island: Optional[str] = None     # None = applies across markets
    polarity: Literal["works", "fails"] = "works"
    text: str                        # <= 30 words, idea-agnostic where possible ("Japan: quiet seasonal ritual beats hype")
    gene_key: Optional[str] = None   # the transferable gene it is about (emotion, format, hook style...) if any
    gene_value: Optional[str] = None
    wins: int = 0                    # evidence: ads matching the lesson that survived / won
    total: int = 0                   # evidence: ads matching the lesson
    evidence_ad_ids: list[str] = Field(default_factory=list)
    source: Literal["llm_distilled", "synthetic"] = "llm_distilled"  # simulated-crowd evidence, never real people


class Twin(BaseModel):
    """A simulated crowd member stored as a first-class, persistent node in the ONE shared TuringDB graph
    ("digital twins stored as graph nodes"). Synthesised by an LLM from web research — never a real person.
    Reused across runs: the same twin can judge ads of different ideas (CONTRACT §10)."""
    id: str                          # "twin_" + short hash
    island: str
    name: str
    age_band: str = ""               # "18-24" | "25-34" | "35-44" | "45-54" | "55-64" | "65+"
    occupation: str = ""
    segment: str = ""                # researched audience segment (IslandProfile.persona_hints) it belongs to
    interests: list[str] = Field(default_factory=list)
    values: str = ""
    created_run_id: str = ""
    idea_first_seen: str = ""
    finding_ids: list[str] = Field(default_factory=list)  # research findings it was synthesised from
    runs_seen: int = 0               # runs whose crowd included this twin (incl. the current one)
    last_seen: float = 0.0           # unix time of the latest run that assembled it (recency ranking)
    provenance: str = "synthesised by LLM from web research — simulated, not a real person"


class Brief(BaseModel):
    # The idea is the ONLY required human input. Every field below it is DERIVED by
    # research (event brief_derived) and editable by the human at the research gate.
    # The defaults are only used by legacy runs and offline tests.
    idea: str = "A London specialty café launching a winter drink"
    product: str = "Winter spiced oat-milk latte"
    brand: str = "Ember & Oak (London specialty café)"
    audience_notes: str = "Commuters and locals who value craft coffee, warmth and neighbourhood spaces."
    brand_rules: list[str] = Field(default_factory=lambda: [
        "Tone is warm and local",
        "No health claims",
        "No discount or price-promotion language",
    ])
    banned_claims: list[str] = Field(default_factory=lambda: [
        "health benefits", "boosts immunity", "cheapest", "% off", "free",
    ])
    locked_genes: dict[str, str] = Field(default_factory=dict)  # gene key -> fixed value
    islands: list[str] = Field(default_factory=lambda: ["UK", "Japan", "US"])
    population_per_island: int = 10   # 3 islands x 10 = the 30-card wall
    generations: int = 3
    product_image_url: Optional[str] = None  # if set, fal edit endpoint puts the real product in renders


class BreederSettings(BaseModel):
    selection_pressure: float = 0.5   # 0 = gentle (keep many, big tournaments are small), 1 = brutal
    elite_count: int = 2              # per island, copied unchanged into next gen
    parents_count: int = 4            # per island at pressure 0, picked by tournament selection (scaled by 1-0.8p: 4/2/1)
    mutation_rate: float = 0.3        # probability each child gets >=1 mutated gene
    exploration: float = 0.25         # share of mutations drawn at random instead of gene-bank priors
    judge: Literal["auto", "local_crowd", "mirofish"] = "local_crowd"  # MiroFish skipped for the hackathon; auto = mirofish with fallback
    auto_approve: bool = False        # if False, run pauses at the human gate every generation
    migrate_every: int = 2            # migrate 1 elite between islands every N generations (0 = off)
    render_survivors: bool = False    # fal key images for survivors (costs money; ask before big batches)
    research: Literal["auto", "firecrawl", "claude_web_search", "model_knowledge", "synthetic"] = "auto"
    research_queries_per_island: int = 5
    auto_approve_research: bool = False  # if False, run pauses at the research gate before gen 0
    auto_finish: bool = False         # if True: when evolution completes, start the finals and finish (winner = best fitness) -> winner chain
    jev_weight: float = 0.5           # ensemble = (1-w)*crowd + w*Jev (0.5 = equal weights; 0 = crowd only)


# --------------------------------------------------------------------------- #
# Ads & reactions
# --------------------------------------------------------------------------- #


class AdStatus(str, Enum):
    alive = "alive"
    dead = "dead"
    rescued = "rescued"
    vetoed = "vetoed"


KilledBy = Literal["predator_brand", "predator_truth", "selection", "human_veto"]
Origin = Literal["seed", "crossover", "mutation", "elite", "migrant"]


class Asset(BaseModel):
    kind: Literal["image", "video", "audio"] = "image"
    url: str                       # local served path, e.g. /runs/<run_id>/assets/<file>.png
    source_url: Optional[str] = None  # original fal URL (may expire)
    model: str = ""                # fal endpoint id, or "placeholder"
    prompt: str = ""
    cost_usd: float = 0.0


class Reaction(BaseModel):
    ad_id: str
    judge: str                      # human-readable SOURCE_LABELS value
    judge_kind: JudgeKind
    island: Optional[str] = None
    score: float                    # 0..1
    metrics: dict[str, float] = Field(default_factory=dict)  # spread, sentiment, appeal, believability, clarity, brand_fit, intent
    quote: Optional[str] = None     # persona one-liner / interview quote / predator reason
    persona: Optional[str] = None   # who said it (simulated persona name, or "brox twin, UK, 34")
    provenance: Optional[str] = None  # e.g. "brox Decision Driver (imported by hand)", "MiroFish sim <id> round 3"
    simulated: bool = True          # False ONLY for brox twins and room votes


class Ad(BaseModel):
    id: str = Field(default_factory=lambda: "ad_" + uuid.uuid4().hex[:8])
    run_id: str
    generation: int
    island: str
    parents: list[str] = Field(default_factory=list)
    origin: Origin = "seed"
    mutated_genes: list[str] = Field(default_factory=list)
    inspired_by: list[str] = Field(default_factory=list)  # Finding ids from the research dossier
    lessons_used: list[str] = Field(default_factory=list)  # Lesson ids from EARLIER runs (cross-idea memory)
    genome: Genome
    headline: str
    script: str                    # <= 60 words
    species_name: str              # e.g. "Espresso sentimentalis"
    status: AdStatus = AdStatus.alive
    fitness: dict[str, float] = Field(default_factory=dict)  # judge_kind -> 0..1
    cause_of_death: Optional[str] = None
    killed_by: Optional[KilledBy] = None
    assets: list[Asset] = Field(default_factory=list)
    cost_usd: float = 0.0          # LLM + render spend attributed to this ad
    created_at: float = Field(default_factory=time.time)

    @property
    def primary_fitness(self) -> float:
        for k in ("ensemble", "mirofish", "local_crowd"):
            if k in self.fitness:
                return self.fitness[k]
        return 0.0


# --------------------------------------------------------------------------- #
# Generations, finals, runs
# --------------------------------------------------------------------------- #

GenerationStatus = Literal["breeding", "screening", "judging", "awaiting_approval", "approved", "committed"]


class Generation(BaseModel):
    index: int
    status: GenerationStatus = "breeding"
    ad_ids: list[str] = Field(default_factory=list)
    commits: dict[str, str] = Field(default_factory=dict)  # island -> TuringDB commit id
    judge_used: Optional[str] = None                       # SOURCE_LABELS value actually used
    fallback_used: bool = False
    duration_s: float = 0.0


class Finals(BaseModel):
    finalist_ids: list[str] = Field(default_factory=list)  # top 3 overall
    labels: dict[str, str] = Field(default_factory=dict)   # "A"/"B"/"C" -> ad_id (blind for the room)
    votes: dict[str, int] = Field(default_factory=dict)    # label -> count
    voting_open: bool = False
    brox_imported: bool = False
    brox_source: Optional[Literal["manual", "api"]] = None


RunStatus = Literal["created", "researching", "awaiting_research_approval", "running", "awaiting_approval", "finals", "finished", "error"]


class JevFeasibility(BaseModel):
    """Jev's verdict on the idea + derived brief at the research gate (never blocks the run)."""
    score: float = 0.0               # 0..10, one decimal
    verdict: Literal["pass", "concerns", "rethink"] = "concerns"
    reasons: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    quote: str = ""
    model: str = ""
    cost_usd: float = 0.0


class Run(BaseModel):
    id: str = Field(default_factory=lambda: "run_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:4])
    brief: Brief
    settings: BreederSettings = Field(default_factory=BreederSettings)
    status: RunStatus = "created"
    current_generation: int = -1
    generations: list[Generation] = Field(default_factory=list)
    ads: dict[str, Ad] = Field(default_factory=dict)
    finals: Finals = Field(default_factory=Finals)
    research: Optional[ResearchDossier] = None
    prior_lessons: list[Lesson] = Field(default_factory=list)   # loaded from the gene bank before research/seeding
    lessons: list[Lesson] = Field(default_factory=list)         # distilled from THIS run at the end
    twins: dict[str, Twin] = Field(default_factory=dict)        # the run's simulated crowd (twin id -> Twin)
    jev_feasibility: Optional[JevFeasibility] = None             # Jev's research-gate verdict (CONTRACT §11)
    scripts: dict[str, "AdScripts"] = Field(default_factory=dict)  # ad_id -> winner video scripts (CONTRACT §13)
    parent_run_id: Optional[str] = None       # set for forks / rollbacks
    forked_from_generation: Optional[int] = None
    cost_usd_total: float = 0.0
    created_at: float = Field(default_factory=time.time)


# --------------------------------------------------------------------------- #
# Events — append-only log, the source of truth for live UI AND replay.
# See docs/CONTRACT.md for the payload of every event type.
# --------------------------------------------------------------------------- #

EventType = Literal[
    "run_started",          # {run: Run (without ads)}
    "prior_lessons_loaded", # {lessons: [Lesson], cross_idea_stats: {island: {gene_key: [{value, win_rate, n}]}}, ms, backend}
    "lessons_learned",      # {lessons: [Lesson], commit}
    "crowd_assembled",      # {island, twins: [Twin], reused: int, new: int}   (before judging gen 0)
    "jev_feasibility",      # {score (0-10), verdict: "pass"|"concerns"|"rethink", reasons, risks, quote, model, cost_usd}
    "jev_scored",           # {ad_id, island, generation, score (0-10), metrics: {strategy_fit, originality, believability,
                            #  claim_risk} (0-10), quote, model, reaction: Reaction, fitness: {jev, ensemble, <crowd kind>}}
    "twin_reacted",         # {ad_id, twin_id, island, score (0..1), would: "buy"|"share"|"ignore",
                            #  metrics: {appeal, believability, clarity, brand_fit, intent} (1-5), quote}
    "feed_round",           # {island, generation, picks: [{twin_id, stop: ad_id, share: ad_id|null}], ad_ids, n_twins}
    "research_started",     # {idea, islands, provider, plan: [{query_id, island, category, query}]}
    "research_query",       # {query_id, island, category, query, provider, status: "running"|"done"|"failed", results: int}
    "research_source",      # {source: Source}
    "research_finding",     # {finding: Finding}
    "research_competitor",  # {competitor: Competitor}
    "research_profile",     # {profile: IslandProfile}
    "brief_derived",        # {brief: Brief (full, derived from idea + research)}
    "research_done",        # {provider, fallback_used, cached, counts: {sources, findings, competitors}, credits_used, cost_usd, duration_s, note}
    "research_awaiting_approval",  # {}
    "human_drop_finding",   # {finding_id, reason}
    "human_approve_research",  # {brief: Brief (full, after human edits), reason}
    "run_forked",           # {parent_run_id, from_generation, reason}
    "generation_started",   # {generation, phase: "seed"|"breed"}
    "ad_born",              # {ad: Ad}
    "gen_seeded",           # {generation, ad_ids, count}
    "predator_verdict",     # {ad_id, predator: "predator_brand"|"predator_truth", verdict: "pass"|"kill", reason}
    "ad_killed",            # {ad_id, generation, killed_by, cause_of_death}
    "feed_post",            # {ad_id, island, actor, action: "post"|"repost"|"reply"|"like"|"ignore", text}  (MiroFish feed / panel chatter)
    "ad_scored",            # {ad_id, reaction: Reaction, fitness: {judge_kind: score}}
    "judging_done",         # {generation, island, judge, judge_kind, duration_s, fallback_used, note}
    "awaiting_approval",    # {generation, summary: {island: {alive, dead, best_fitness, mean_fitness}}}
    "human_veto",           # {ad_id, lineage_ad_ids, reason}
    "human_rescue",         # {ad_id, reason}
    "human_lock_gene",      # {gene, value | null (= unlock), reason}
    "human_set_pressure",   # {settings: BreederSettings (full), changed: {...}, reason}
    "human_approve",        # {generation, reason}
    "selection_done",       # {generation, island, elites, parents, culled}
    "ad_culled",            # {ad_id, generation, cause_of_death}   (killed by selection, not predators)
    "generation_committed", # {generation, commits: {island: commit_id}, stats: {island: {best, mean, alive}}}
    "asset_rendered",       # {ad_id, asset: Asset}
    "cost_update",          # {delta_usd, total_usd, item, category: "llm"|"render"|"scrape"}
    "finals_started",       # {finals: Finals}
    "finals_exported",      # {text}
    "finals_imported",      # {reactions: [Reaction], source: "manual"|"api"}
    "vote_cast",            # {label, votes: {label: count}}
    "run_finished",         # {winner_id, stats: {ads_bred, opinions, generations, minutes, cost_usd}}
    "genebank_query",       # {name, cypher, rows, ms}
    "log",                  # {level: "info"|"warn"|"error", message}
    # winner video scripts + voice (CONTRACT §13)
    "scripts_generated",    # {ad_id, scripts: [VideoScript]}
    "script_scored",        # {ad_id, score: ScriptScore}   (one per script)
    "script_selected",      # {ad_id, script_id, by: "crowd+jev"|"human", reason}
    "voice_matched",        # {ad_id, script_id, choice: VoiceChoice}
    "voiceover_rendered",   # {ad_id, script_id, asset: Asset(kind="audio")}
]


class Event(BaseModel):
    seq: int
    ts: float = Field(default_factory=time.time)
    run_id: str
    type: EventType
    data: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- winner video scripts + voice (CONTRACT §13)
class VoiceSpec(BaseModel):
    gender: Literal["female", "male", "neutral"] = "female"
    age: Literal["young", "middle_aged", "old"] = "middle_aged"
    accent: str = "american"        # free text, e.g. "british RP", "american", "japanese", "australian"
    language: str = "en"            # ISO 639-1
    delivery: Literal["posh", "energetic", "happy", "warm", "calm", "narrator", "conversational",
                      "authoritative", "playful"] = "warm"
    pace: Literal["slow", "medium", "fast"] = "medium"
    energy: int = Field(default=3, ge=1, le=5)
    notes: str = ""


class Scene(BaseModel):
    idx: int
    start_s: float
    end_s: float
    shot: str = ""
    camera: str = ""
    on_screen_text: str = ""
    visual_prompt: str = ""
    motion_prompt: str = ""


class Voiceover(BaseModel):
    text: str = ""
    language: str = "en"


class VideoScript(BaseModel):
    id: str = Field(default_factory=lambda: "scr_" + uuid.uuid4().hex[:8])
    ad_id: str = ""
    run_id: str = ""
    n: int = 1
    title: str = ""
    concept: str = ""
    target: str = ""
    duration_s: float = 20
    scenes: list[Scene] = Field(default_factory=list)
    voiceover: Voiceover = Field(default_factory=Voiceover)
    voice_spec: VoiceSpec = Field(default_factory=VoiceSpec)
    music_mood: str = ""
    rationale: str = ""
    created_by: str = ""


class ScriptScore(BaseModel):
    script_id: str
    island: str = ""
    crowd: float = 0.0              # 0..1 = 0.4 * twin rating + 0.6 * rank-normalised feed attention (like §12)
    jev: float = 0.0                # 0..1 = Jev overall / 10 (0.0 and jev_ok=False when Jev was unavailable)
    fitness: float = 0.0            # ensemble_fitness(crowd, jev, run.settings.jev_weight); = crowd if not jev_ok
    stops: Optional[int] = None     # twins that would stop scrolling for this script
    likes: Optional[int] = None     # twins that would share it
    top_quotes: list[str] = Field(default_factory=list)  # <= 3, "Name: why" (simulated twins) / "Jev: ..."
    judge: str = ""                 # SOURCE_LABELS values joined with " + "
    # additive detail (CONTRACT §13)
    rating: float = 0.0             # 0..1 mean weighted 1-5 twin rating
    attention: float = 0.0          # 0..1 (stops + 0.5 * shares) / twins
    n_twins: int = 0
    jev_ok: bool = False
    jev_metrics: dict[str, float] = Field(default_factory=dict)  # strategy_fit, originality, believability, claim_risk, voice_fit (0-10)
    jev_quote: str = ""
    judges: list[str] = Field(default_factory=list)  # SOURCE_LABELS values actually used
    simulated: bool = True


class VoiceChoice(BaseModel):
    script_id: str = ""
    provider: Literal["elevenlabs", "fal-elevenlabs", "none"] = "none"
    voice_id: str = ""
    name: str = ""
    gender: str = ""
    age: str = ""
    accent: str = ""
    language: str = ""
    descriptive: str = ""
    use_case: str = ""
    preview_url: Optional[str] = None
    match_score: float = 0.0
    why: str = ""
    candidates: list[dict[str, Any]] = Field(default_factory=list)  # [{voice_id,name,match_score,labels}] <= 5


class AdScripts(BaseModel):
    """run.scripts[ad_id] (CONTRACT §13): the winner's 10 video scripts, their scores, the pick and its voice."""
    scripts: list[VideoScript] = Field(default_factory=list)
    scores: dict[str, ScriptScore] = Field(default_factory=dict)      # script_id -> score
    selected: Optional[str] = None                                    # script_id
    selected_by: Optional[Literal["crowd+jev", "human"]] = None
    selected_reason: str = ""
    voice: dict[str, VoiceChoice] = Field(default_factory=dict)       # script_id -> VoiceChoice
    voiceovers: dict[str, Asset] = Field(default_factory=dict)        # script_id -> Asset(kind="audio")


Run.model_rebuild()
