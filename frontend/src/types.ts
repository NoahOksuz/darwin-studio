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

export const SOURCE_LABELS: Record<string, string> = {
  mirofish: 'Simulated crowd (MiroFish)',
  local_crowd: 'Simulated panel (LLM fallback)',
  brox: 'brox twins (real-person twins)',
  brox_manual: 'brox twins (real-person twins) — imported by hand',
  brox_test: 'TEST FIXTURE / synthetic paste — NOT real brox data',
  room_vote: 'Room vote (live audience)',
  predator_brand: 'Predator: brand-safety agent (LLM)',
  predator_truth: 'Predator: truth/claims agent (LLM)',
}

export interface Brief {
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
}

export type AdStatus = 'alive' | 'dead' | 'rescued' | 'vetoed'
export type KilledBy = 'predator_brand' | 'predator_truth' | 'selection' | 'human_veto'
export type Origin = 'seed' | 'crossover' | 'mutation' | 'elite' | 'migrant'

export interface Asset {
  kind: 'image' | 'video'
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

/** Mirrors Ad.primary_fitness in models.py */
export function primaryFitness(ad: Ad): number {
  for (const k of ['mirofish', 'local_crowd']) {
    if (k in ad.fitness) return ad.fitness[k]
  }
  return 0
}
export function primaryFitnessKind(ad: Ad): JudgeKind | null {
  if ('mirofish' in ad.fitness) return 'mirofish'
  if ('local_crowd' in ad.fitness) return 'local_crowd'
  return null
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

export type RunStatus = 'created' | 'running' | 'awaiting_approval' | 'finals' | 'finished' | 'error'

export interface Run {
  id: string
  brief: Brief
  settings: BreederSettings
  status: RunStatus
  current_generation: number
  generations: Generation[]
  ads: Record<string, Ad>
  finals: Finals
  parent_run_id?: string | null
  forked_from_generation?: number | null
  cost_usd_total: number
  created_at: number
}

export type EventType =
  | 'run_started'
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

export interface Event {
  seq: number
  ts: number
  run_id: string
  type: EventType
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: Record<string, any>
}

// ---- defaults (mirror of the pydantic defaults; used only when the backend is offline) ----

export const DEFAULT_BRIEF: Brief = {
  product: 'Winter spiced oat-milk latte',
  brand: 'Ember & Oak (London specialty café)',
  audience_notes: 'Commuters and locals who value craft coffee, warmth and neighbourhood spaces.',
  brand_rules: ['Tone is warm and local', 'No health claims', 'No discount or price-promotion language'],
  banned_claims: ['health benefits', 'boosts immunity', 'cheapest', '% off', 'free'],
  locked_genes: {},
  islands: ['UK', 'Japan', 'US'],
  population_per_island: 10,
  generations: 3,
  product_image_url: null,
}

export const DEFAULT_SETTINGS: BreederSettings = {
  selection_pressure: 0.5,
  elite_count: 2,
  parents_count: 6,
  mutation_rate: 0.3,
  exploration: 0.25,
  judge: 'auto',
  auto_approve: false,
  migrate_every: 2,
  render_survivors: false,
}

export const EMPTY_FINALS: Finals = {
  finalist_ids: [],
  labels: {},
  votes: {},
  voting_open: false,
  brox_imported: false,
  brox_source: null,
}
