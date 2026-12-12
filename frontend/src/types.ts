// Mirror of backend/models.py — keep EXACTLY in sync (CONTRACT §1).

export const GENE_KEYS = [
  'hook',
  'angle',
  'emotion',
  'format',
  'visual_motif',
  'claim',
  'cta',
  'audience_lens',
] as const
export type GeneKey = (typeof GENE_KEYS)[number]

export type Genome = Record<GeneKey, string>

export type JudgeKind =
  | 'mirofish'
  | 'local_crowd'
  | 'brox'
  | 'room_vote'
  | 'predator_brand'
  | 'predator_truth'
  | 'jev'

export const SOURCE_LABELS: Record<string, string> = {
  mirofish: 'Simulated crowd (MiroFish)',
  local_crowd: 'Simulated crowd — digital twins (LLM)',
  brox: 'brox twins (real-person twins)',
  brox_manual: 'brox twins (real-person twins) — imported by hand',
  brox_test: 'TEST FIXTURE / synthetic paste — NOT real brox data',
  room_vote: 'Room vote (live audience)',
  predator_brand: 'Predator: brand-safety agent (LLM)',
  predator_truth: 'Predator: truth/claims agent (LLM)',
  jev: 'Jev — independent judge agent (Claude Opus)',
}

/** Judge labels recorded by older backends -> today's label (recorded runs keep the old strings in their events). */
export const LEGACY_JUDGE_LABELS: Record<string, string> = {
  'Simulated panel (LLM fallback)': SOURCE_LABELS.local_crowd,
}

/** Display label for a judge: accepts a judge kind or a recorded judge string (legacy strings are mapped). */
export function displayJudge(s?: string | null): string {
  if (!s) return ''
  return SOURCE_LABELS[s] ?? LEGACY_JUDGE_LABELS[s] ?? s
}

// ---- Research (CONTRACT §8 v2): the ONLY human input is the idea ----

export const RESEARCH_CATEGORIES = ['demographics', 'competitors', 'seasonal', 'culture', 'channels', 'regulation'] as const
export type ResearchCategory = (typeof RESEARCH_CATEGORIES)[number]
export type ResearchProvider = 'firecrawl' | 'claude_web_search' | 'model_knowledge' | 'synthetic'
export type ResearchSetting = 'auto' | ResearchProvider

export const RESEARCH_PROVIDER_LABELS: Record<string, string> = {
  firecrawl: 'Web research (Firecrawl) — sourced',
  claude_web_search: 'Web research (Claude web search) — sourced',
  model_knowledge: 'Model knowledge — UNSOURCED',
  synthetic: 'Synthetic sample (offline) — not real research',
}

export interface Source {
  id: string
  url: string
  title: string
  island?: string | null
  query: string
  provider: ResearchProvider
  snippet: string
  fetched_at: number
}

export interface Finding {
  id: string
  island?: string | null
  category: ResearchCategory
  text: string
  source_ids: string[]
  confidence: number
  provider: ResearchProvider
  dropped: boolean
}

export interface Competitor {
  name: string
  island?: string | null
  angle: string
  source_ids: string[]
  provider: ResearchProvider
}

export interface IslandProfile {
  island: string
  audience_notes: string
  persona_hints: string[]
  seasonal_context: string
  cultural_notes: string
  finding_ids: string[]
}

export interface ResearchDossier {
  idea: string
  provider: ResearchProvider
  fallback_used: boolean
  cached: boolean
  sources: Source[]
  findings: Finding[]
  competitors: Competitor[]
  islands: Record<string, IslandProfile>
  credits_used: number
  cost_usd: number
  duration_s: number
  approved: boolean
}

// ---- Cross-idea memory (CONTRACT §9 v3) ----

/** A transferable lesson distilled from a finished run (simulated-crowd evidence, never real people). */
export interface Lesson {
  id: string
  run_id: string
  idea: string
  island?: string | null
  polarity: 'works' | 'fails'
  text: string
  gene_key?: string | null
  gene_value?: string | null
  wins: number
  total: number
  evidence_ad_ids: string[]
  source: 'llm_distilled' | 'synthetic'
}

// ---- Persistent crowd twins (CONTRACT §10 v4) ----

/** A simulated crowd member stored as a persistent graph node and reused across runs. NOT a real person. */
export interface Twin {
  id: string
  island: string
  name: string
  age_band: string
  occupation: string
  segment: string
  interests: string[]
  values: string
  created_run_id: string
  idea_first_seen: string
  finding_ids: string[]
  runs_seen: number
  last_seen?: number
  provenance: string
}

export type TwinWould = 'buy' | 'share' | 'ignore'

/** crowd_assembled payload */
export interface CrowdAssembledData {
  island: string
  twins: Twin[]
  reused: number
  new: number
}

/** twin_reacted payload (one per twin x judged ad) */
export interface TwinReactedData {
  ad_id: string
  twin_id: string
  island: string
  score: number
  would: TwinWould
  metrics: { appeal: number; believability: number; clarity: number; brand_fit: number; intent: number }
  quote: string
}

/** feed_round payload (CONTRACT §12): comparative judging — each twin scrolls the island's surviving ads in its own
 *  shuffled order and picks one ad it would STOP for (+ optionally one to SHARE) */
export interface FeedPick {
  twin_id: string
  stop: string
  share: string | null
}
export interface FeedRoundData {
  island: string
  generation: number
  picks: FeedPick[]
  ad_ids?: string[]
  n_twins?: number
}

/** cross_idea_stats from prior_lessons_loaded: {island: {gene_key: [{value, win_rate, n}]}} */
export type CrossIdeaStats = Record<string, Record<string, { value: string; win_rate: number; n: number }[]>>

export interface Brief {
  idea: string
  product: string
  brand: string
  audience_notes: string
  brand_rules: string[]
  banned_claims: string[]
  locked_genes: Record<string, string>
  islands: string[]
  population_per_island: number
  generations: number
  product_image_url?: string | null
}

export type JudgeSetting = 'auto' | 'local_crowd' | 'mirofish'

export interface BreederSettings {
  selection_pressure: number
  elite_count: number
  parents_count: number
  mutation_rate: number
  exploration: number
  judge: JudgeSetting
  auto_approve: boolean
  migrate_every: number
  render_survivors: boolean
  research: ResearchSetting
  research_queries_per_island: number
  auto_approve_research: boolean
  auto_finish?: boolean
  /** CONTRACT §11: ensemble = (1-w)*crowd + w*Jev (0.5 = equal weights; 0 = crowd only) */
  jev_weight?: number
}

export type AdStatus = 'alive' | 'dead' | 'rescued' | 'vetoed'
export type KilledBy = 'predator_brand' | 'predator_truth' | 'selection' | 'human_veto'
export type Origin = 'seed' | 'crossover' | 'mutation' | 'elite' | 'migrant'

export interface Asset {
  kind: 'image' | 'video' | 'audio'
  url: string
  source_url?: string | null
  model: string
  prompt: string
  cost_usd: number
}

export interface Reaction {
  ad_id: string
  judge: string
  judge_kind: JudgeKind
  island?: string | null
  score: number
  metrics: Record<string, number>
  quote?: string | null
  persona?: string | null
  provenance?: string | null
  simulated: boolean
  /** frontend only: seq of the finals_imported event that carried this reaction */
  importSeq?: number
}

export interface Ad {
  id: string
  run_id: string
  generation: number
  island: string
  parents: string[]
  origin: Origin
  mutated_genes: string[]
  inspired_by: string[]
  /** Lesson ids from EARLIER runs (cross-idea memory, CONTRACT §9) */
  lessons_used?: string[]
  genome: Genome
  headline: string
  script: string
  species_name: string
  status: AdStatus
  fitness: Record<string, number>
  cause_of_death?: string | null
  killed_by?: KilledBy | null
  assets: Asset[]
  cost_usd: number
  created_at: number
}

/** Mirrors Ad.primary_fitness in models.py (ensemble of crowd + Jev when Jev has scored the ad) */
export function primaryFitness(ad: Ad): number {
  for (const k of ['ensemble', 'mirofish', 'local_crowd']) {
    if (k in ad.fitness) return ad.fitness[k]
  }
  return 0
}
export function primaryFitnessKind(ad: Ad): JudgeKind | null {
  if ('mirofish' in ad.fitness) return 'mirofish'
  if ('local_crowd' in ad.fitness) return 'local_crowd'
  return null
}

/** CONTRACT §11: the crowd part of the fitness (mirofish or local panel), 0..1, or null if not judged. */
export function crowdFitness(ad: Ad): number | null {
  for (const k of ['mirofish', 'local_crowd']) {
    if (k in ad.fitness) return ad.fitness[k]
  }
  return null
}
/** CONTRACT §11: Jev's overall score on a 0..10 scale, or null if Jev has not scored the ad. */
export function jevScore10(ad: Ad): number | null {
  return 'jev' in ad.fitness ? Math.round(ad.fitness.jev * 100) / 10 : null
}
/** mirrors models.ensemble_fitness */
export function ensembleFitness(crowd: number, jev: number, jevWeight: number): number {
  const w = Math.max(0, Math.min(1, jevWeight))
  return Math.round(((1 - w) * crowd + w * jev) * 10000) / 10000
}

/** CONTRACT §11: Jev's research-gate verdict on the idea + derived brief (event jev_feasibility). */
export interface JevFeasibility {
  score: number
  verdict: 'pass' | 'concerns' | 'rethink'
  reasons: string[]
  risks: string[]
  quote: string
  model: string
  cost_usd: number
}

/** CONTRACT §11: Jev's per-ad verdict (event jev_scored), kept UI-side in RunState.jev */
export interface JevAdVerdict {
  ad_id: string
  island: string
  generation: number
  /** 0..10 */
  score: number
  metrics: { strategy_fit: number; originality: number; believability: number; claim_risk: number }
  quote: string
  model: string
  seq: number
}

export type GenerationStatus =
  | 'breeding'
  | 'screening'
  | 'judging'
  | 'awaiting_approval'
  | 'approved'
  | 'committed'

export interface Generation {
  index: number
  status: GenerationStatus
  ad_ids: string[]
  commits: Record<string, string>
  judge_used?: string | null
  fallback_used: boolean
  duration_s: number
}

export interface Finals {
  finalist_ids: string[]
  labels: Record<string, string>
  votes: Record<string, number>
  voting_open: boolean
  brox_imported: boolean
  brox_source?: 'manual' | 'api' | null
}

export type RunStatus =
  | 'created'
  | 'researching'
  | 'awaiting_research_approval'
  | 'running' | 'awaiting_approval' | 'finals' | 'finished' | 'error'

// ---- Winner video scripts + voice (CONTRACT §13) ----

export type VoiceGender = 'female' | 'male' | 'neutral'
export type VoiceAge = 'young' | 'middle_aged' | 'old'
export type VoiceDelivery =
  | 'posh'
  | 'energetic'
  | 'happy'
  | 'warm'
  | 'calm'
  | 'narrator'
  | 'conversational'
  | 'authoritative'
  | 'playful'
export type VoicePace = 'slow' | 'medium' | 'fast'

export interface VoiceSpec {
  gender: VoiceGender
  age: VoiceAge
  /** free text, e.g. "british RP", "american", "japanese" */
  accent: string
  /** ISO code, e.g. "en", "ja" */
  language: string
  delivery: VoiceDelivery
  pace: VoicePace
  /** 1..5 */
  energy: number
  notes: string
}

export interface Scene {
  idx: number
  start_s: number
  end_s: number
  /** what we see */
  shot: string
  /** move / framing */
  camera: string
  /** ≤ 8 words, may be "" */
  on_screen_text: string
  /** text-free image prompt */
  visual_prompt: string
  motion_prompt: string
}

export interface VideoScript {
  /** "scr_xxxxxxxx" */
  id: string
  ad_id: string
  run_id: string
  /** 1..10 */
  n: number
  title: string
  concept: string
  /** which audience segment / lens */
  target: string
  duration_s: number
  /** 3-6 scenes covering 0..duration_s, no gaps */
  scenes: Scene[]
  voiceover: { text: string; language: string }
  voice_spec: VoiceSpec
  music_mood: string
  /** why this fits the demographic */
  rationale: string
  /** LLM model label */
  created_by: string
}

export interface ScriptScore {
  script_id: string
  island: string
  /** 0..1 */
  crowd: number
  /** 0..1 */
  jev: number
  /** 0..1, same ensemble weight as the run */
  fitness: number
  stops?: number | null
  likes?: number | null
  /** ≤ 3 */
  top_quotes: string[]
  /** judge labels (SOURCE_LABELS) */
  judge?: string | null
  judges?: string[] | null
}

export interface VoiceCandidate {
  voice_id: string
  name: string
  match_score: number
  labels: Record<string, string>
}

export interface VoiceChoice {
  script_id: string
  provider: 'elevenlabs' | 'fal-elevenlabs' | 'none'
  voice_id: string
  name: string
  gender: string
  age: string
  accent: string
  language: string
  descriptive: string
  use_case: string
  preview_url?: string | null
  /** 0..1 */
  match_score: number
  why: string
  /** ≤ 5 */
  candidates: VoiceCandidate[]
}

export type ScriptSelectedBy = 'crowd+jev' | 'human'

/** run.scripts[ad_id] */
export interface AdScripts {
  scripts: VideoScript[]
  scores: Record<string, ScriptScore>
  selected: string | null
  selected_by: ScriptSelectedBy | null
  /** UI-side extra: the reason sent with script_selected */
  selected_reason?: string | null
  voice: Record<string, VoiceChoice>
  voiceovers: Record<string, Asset>
}

export function emptyAdScripts(): AdScripts {
  return { scripts: [], scores: {}, selected: null, selected_by: null, selected_reason: null, voice: {}, voiceovers: {} }
}

export interface Run {
  id: string
  brief: Brief
  settings: BreederSettings
  status: RunStatus
  current_generation: number
  generations: Generation[]
  ads: Record<string, Ad>
  finals: Finals
  research?: ResearchDossier | null
  prior_lessons?: Lesson[]
  lessons?: Lesson[]
  /** CONTRACT §10: the run's persistent crowd (twin id -> Twin) */
  twins?: Record<string, Twin>
  /** CONTRACT §11: Jev's research-gate verdict */
  jev_feasibility?: JevFeasibility | null
  parent_run_id?: string | null
  forked_from_generation?: number | null
  /** CONTRACT §13: winner video scripts per ad */
  scripts?: Record<string, AdScripts>
  cost_usd_total: number
  created_at: number
}

export type EventType =
  | 'run_started'
  | 'prior_lessons_loaded'
  | 'lessons_learned'
  | 'crowd_assembled'
  | 'twin_reacted'
  | 'feed_round'
  | 'jev_feasibility'
  | 'jev_scored'
  | 'research_started'
  | 'research_query'
  | 'research_source'
  | 'research_finding'
  | 'research_competitor'
  | 'research_profile'
  | 'brief_derived'
  | 'research_done'
  | 'research_awaiting_approval'
  | 'human_drop_finding'
  | 'human_approve_research'
  | 'run_forked'
  | 'generation_started'
  | 'ad_born'
  | 'gen_seeded'
  | 'predator_verdict'
  | 'ad_killed'
  | 'feed_post'
  | 'ad_scored'
  | 'judging_done'
  | 'awaiting_approval'
  | 'human_veto'
  | 'human_rescue'
  | 'human_lock_gene'
  | 'human_set_pressure'
  | 'human_approve'
  | 'selection_done'
  | 'ad_culled'
  | 'generation_committed'
  | 'asset_rendered'
  | 'cost_update'
  | 'finals_started'
  | 'finals_exported'
  | 'finals_imported'
  | 'vote_cast'
  | 'run_finished'
  | 'genebank_query'
  | 'log'
  // CONTRACT §13: winner video scripts + voice
  | 'scripts_generated'
  | 'script_scored'
  | 'script_selected'
  | 'voice_matched'
  | 'voiceover_rendered'

export interface Event {
  seq: number
  ts: number
  run_id: string
  type: EventType
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: Record<string, any>
}

// ---- defaults (mirror of the pydantic defaults; used only when the backend is offline) ----

export const DEFAULT_IDEA = 'A London specialty café launching a winter drink'

export const DEFAULT_BRIEF: Brief = {
  idea: DEFAULT_IDEA,
  product: 'Winter spiced oat-milk latte',
  brand: 'Ember & Oak (London specialty café)',
  audience_notes: 'Commuters and locals who value craft coffee, warmth and neighbourhood spaces.',
  brand_rules: ['Tone is warm and local', 'No health claims', 'No discount or price-promotion language'],
  banned_claims: ['health benefits', 'boosts immunity', 'cheapest', '% off', 'free'],
  locked_genes: {},
  islands: ['UK', 'US'],
  population_per_island: 10,
  generations: 3,
  product_image_url: null,
}

export const DEFAULT_SETTINGS: BreederSettings = {
  selection_pressure: 0.5,
  elite_count: 2,
  parents_count: 4,
  mutation_rate: 0.3,
  exploration: 0.25,
  judge: 'auto',
  auto_approve: true,
  migrate_every: 2,
  render_survivors: false,
  research: 'auto',
  research_queries_per_island: 5,
  auto_approve_research: true,
  auto_finish: true,
  jev_weight: 0.5,
}

export function emptyDossier(idea = ''): ResearchDossier {
  return {
    idea,
    provider: 'synthetic',
    fallback_used: false,
    cached: false,
    sources: [],
    findings: [],
    competitors: [],
    islands: {},
    credits_used: 0,
    cost_usd: 0,
    duration_s: 0,
    approved: false,
  }
}

export const EMPTY_FINALS: Finals = {
  finalist_ids: [],
  labels: {},
  votes: {},
  voting_open: false,
  brox_imported: false,
  brox_source: null,
}
