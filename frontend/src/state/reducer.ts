// Pure reducer: state = reduce(events). Identical for live and replay (CONTRACT §1, §5).
// Mirrors backend/state.py apply_event semantics, plus UI-only derived extras.
import type {
  Ad,
  BreederSettings,
  Brief,
  Event,
  Finals,
  Generation,
  GenerationStatus,
  Reaction,
  RunStatus,
} from '../types'
import { DEFAULT_BRIEF, DEFAULT_SETTINGS, EMPTY_FINALS } from '../types'

export interface FeedPost {
  seq: number
  ts: number
  ad_id: string
  island: string
  actor: string
  action: string
  text: string
}

export interface PredatorVerdict {
  ad_id: string
  predator: 'predator_brand' | 'predator_truth'
  verdict: 'pass' | 'kill'
  reason: string
}

export interface HumanAction {
  seq: number
  ts: number
  type: string
  summary: string
  reason: string
  ad_id?: string
}

export interface CostItem {
  seq: number
  delta_usd: number
  item: string
  category: string
}

export interface JudgingInfo {
  generation: number
  island: string
  judge: string
  judge_kind: string
  duration_s: number
  fallback_used: boolean
  note?: string
}

export interface GenebankQuery {
  seq: number
  name: string
  cypher: string
  rows: Record<string, unknown>[]
  ms: number
  backend?: string
}

export interface IslandStat {
  best: number
  mean: number
  alive: number
}

export interface LogLine {
  seq: number
  level: string
  message: string
}

export interface RunState {
  // --- Run (models.Run) ---
  id: string
  brief: Brief
  settings: BreederSettings
  status: RunStatus
  current_generation: number
  generations: Generation[]
  ads: Record<string, Ad>
  finals: Finals
  parent_run_id: string | null
  forked_from_generation: number | null
  cost_usd_total: number
  created_at: number
  // --- derived extras ---
  lastSeq: number
  firstTs: number
  lastTs: number
  eventCount: number
  phase: string
  feed: FeedPost[]
  verdicts: Record<string, PredatorVerdict[]>
  reactions: Record<string, Reaction[]>
  bornSeq: Record<string, number>
  diedSeq: Record<string, number>
  costs: { total: number; byCategory: Record<string, number>; items: CostItem[] }
  humanLog: HumanAction[]
  genebankQueries: GenebankQuery[]
  judging: Record<number, Record<string, JudgingInfo>>
  awaiting: { generation: number; summary: Record<string, Record<string, number>> } | null
  genStats: Record<number, Record<string, IslandStat>>
  selection: Record<number, Record<string, { elites: string[]; parents: string[]; culled: string[] }>>
  exportedText: string | null
  winnerId: string | null
  finishStats: Record<string, number> | null
  logs: LogLine[]
}

export function initialState(runId = ''): RunState {
  return {
    id: runId,
    brief: DEFAULT_BRIEF,
    settings: DEFAULT_SETTINGS,
    status: 'created',
    current_generation: -1,
    generations: [],
    ads: {},
    finals: EMPTY_FINALS,
    parent_run_id: null,
    forked_from_generation: null,
    cost_usd_total: 0,
    created_at: 0,
    lastSeq: -1,
    firstTs: 0,
    lastTs: 0,
    eventCount: 0,
    phase: 'waiting',
    feed: [],
    verdicts: {},
    reactions: {},
    bornSeq: {},
    diedSeq: {},
    costs: { total: 0, byCategory: {}, items: [] },
    humanLog: [],
    genebankQueries: [],
    judging: {},
    awaiting: null,
    genStats: {},
    selection: {},
    exportedText: null,
    winnerId: null,
    finishStats: null,
    logs: [],
  }
}

const FEED_CAP = 300
const LOG_CAP = 200

function upsertGen(
  gens: Generation[],
  index: number,
  patch: Partial<Generation> = {},
): Generation[] {
  const i = gens.findIndex((g) => g.index === index)
  if (i < 0) {
    const g: Generation = {
      index,
      status: 'breeding',
      ad_ids: [],
      commits: {},
      judge_used: null,
      fallback_used: false,
      duration_s: 0,
      ...patch,
    }
    return [...gens, g].sort((a, b) => a.index - b.index)
  }
  const copy = gens.slice()
  copy[i] = { ...copy[i], ...patch }
  return copy
}

function genStatus(gens: Generation[], index: number, status: GenerationStatus): Generation[] {
  // never move a generation's status backwards past committed
  const g = gens.find((x) => x.index === index)
  if (g && g.status === 'committed') return gens
  return upsertGen(gens, index, { status })
}

function patchAd(s: RunState, id: string, patch: Partial<Ad>): Record<string, Ad> {
  const ad = s.ads[id]
  if (!ad) return s.ads
  return { ...s.ads, [id]: { ...ad, ...patch } }
}

function human(s: RunState, ev: Event, summary: string, ad_id?: string): HumanAction[] {
  return [
    ...s.humanLog,
    { seq: ev.seq, ts: ev.ts, type: ev.type, summary, reason: String(ev.data.reason ?? ''), ad_id },
  ]
}

function name(s: RunState, id: string): string {
  return s.ads[id]?.species_name ?? id
}

export function reduce(prev: RunState, ev: Event): RunState {
  // dedupe / ordering guard: events are applied once, in seq order
  if (ev.seq <= prev.lastSeq) return prev
  const d = ev.data ?? {}
  let s: RunState = {
    ...prev,
    id: prev.id || ev.run_id,
    lastSeq: ev.seq,
    eventCount: prev.eventCount + 1,
    firstTs: prev.firstTs || ev.ts,
    lastTs: ev.ts,
  }

  switch (ev.type) {
    case 'run_started': {
      const run = d.run ?? {}
      s = {
        ...s,
        id: run.id ?? s.id,
        brief: { ...DEFAULT_BRIEF, ...(run.brief ?? {}) },
        settings: { ...DEFAULT_SETTINGS, ...(run.settings ?? {}) },
        status: 'running',
        current_generation: run.current_generation ?? s.current_generation,
        finals: { ...EMPTY_FINALS, ...(run.finals ?? {}) },
        parent_run_id: run.parent_run_id ?? s.parent_run_id,
        forked_from_generation: run.forked_from_generation ?? s.forked_from_generation,
        cost_usd_total: run.cost_usd_total ?? s.cost_usd_total,
        created_at: run.created_at ?? ev.ts,
        phase: 'started',
      }
      if (Array.isArray(run.generations) && run.generations.length) s.generations = run.generations
      if (run.ads && typeof run.ads === 'object') s.ads = { ...s.ads, ...run.ads }
      break
    }
    case 'run_forked':
      s = {
        ...s,
        parent_run_id: d.parent_run_id ?? null,
        forked_from_generation: d.from_generation ?? null,
        humanLog: human(s, ev, `Forked from ${d.parent_run_id} at gen ${d.from_generation}`),
      }
      break
    case 'generation_started':
      s = {
        ...s,
        current_generation: d.generation,
        generations: upsertGen(s.generations, d.generation, { status: 'breeding' }),
        phase: d.phase === 'seed' ? 'seeding' : 'breeding',
        awaiting: null,
        status: s.status === 'created' ? 'running' : s.status,
      }
      break
    case 'ad_born': {
      const ad: Ad = d.ad
      if (!ad?.id) break
      const gens = upsertGen(s.generations, ad.generation)
      const g = gens.find((x) => x.index === ad.generation)!
      const ad_ids = g.ad_ids.includes(ad.id) ? g.ad_ids : [...g.ad_ids, ad.id]
      s = {
        ...s,
        ads: { ...s.ads, [ad.id]: { ...ad, assets: ad.assets ?? [], fitness: ad.fitness ?? {} } },
        generations: upsertGen(gens, ad.generation, { ad_ids }),
        bornSeq: { ...s.bornSeq, [ad.id]: ev.seq },
        current_generation: Math.max(s.current_generation, ad.generation),
      }
      break
    }
    case 'gen_seeded': {
      const g = s.generations.find((x) => x.index === d.generation)
      const ids: string[] = d.ad_ids ?? []
      const merged = Array.from(new Set([...(g?.ad_ids ?? []), ...ids]))
      s = { ...s, generations: upsertGen(s.generations, d.generation, { ad_ids: merged }), phase: 'seeded' }
      break
    }
    case 'predator_verdict': {
      const v: PredatorVerdict = {
        ad_id: d.ad_id,
        predator: d.predator,
        verdict: d.verdict,
        reason: d.reason ?? '',
      }
      const gen = s.ads[d.ad_id]?.generation ?? s.current_generation
      s = {
        ...s,
        verdicts: { ...s.verdicts, [d.ad_id]: [...(s.verdicts[d.ad_id] ?? []), v] },
        generations: genStatus(s.generations, gen, 'screening'),
        phase: 'predators hunting',
      }
      break
    }
    case 'ad_killed':
      s = {
        ...s,
        ads: patchAd(s, d.ad_id, {
          status: 'dead',
          killed_by: d.killed_by ?? null,
          cause_of_death: d.cause_of_death ?? null,
        }),
        diedSeq: { ...s.diedSeq, [d.ad_id]: ev.seq },
      }
      break
    case 'feed_post': {
      const post: FeedPost = {
        seq: ev.seq,
        ts: ev.ts,
        ad_id: d.ad_id,
        island: d.island,
        actor: d.actor,
        action: d.action,
        text: d.text ?? '',
      }
      const feed = [...s.feed, post]
      s = { ...s, feed: feed.length > FEED_CAP ? feed.slice(-FEED_CAP) : feed }
      break
    }
    case 'ad_scored': {
      const r: Reaction | undefined = d.reaction
      const ad = s.ads[d.ad_id]
      if (ad) {
        s = { ...s, ads: patchAd(s, d.ad_id, { fitness: { ...ad.fitness, ...(d.fitness ?? {}) } }) }
      }
      if (r) s = { ...s, reactions: { ...s.reactions, [d.ad_id]: [...(s.reactions[d.ad_id] ?? []), r] } }
      const gen = ad?.generation ?? s.current_generation
      s = { ...s, generations: genStatus(s.generations, gen, 'judging'), phase: 'crowd judging' }
      break
    }
    case 'judging_done': {
      const info: JudgingInfo = {
        generation: d.generation,
        island: d.island,
        judge: d.judge,
        judge_kind: d.judge_kind,
        duration_s: d.duration_s ?? 0,
        fallback_used: !!d.fallback_used,
        note: d.note,
      }
      const g = s.generations.find((x) => x.index === d.generation)
      s = {
        ...s,
        judging: { ...s.judging, [d.generation]: { ...(s.judging[d.generation] ?? {}), [d.island]: info } },
        generations: upsertGen(s.generations, d.generation, {
          judge_used: d.judge,
          fallback_used: (g?.fallback_used ?? false) || !!d.fallback_used,
        }),
      }
      break
    }
    case 'awaiting_approval':
      s = {
        ...s,
        status: 'awaiting_approval',
        awaiting: { generation: d.generation, summary: d.summary ?? {} },
        generations: upsertGen(s.generations, d.generation, { status: 'awaiting_approval' }),
        phase: 'awaiting the breeder',
      }
      break
    case 'human_veto': {
      // an explicit (even empty) lineage list is authoritative; [ad_id] only for events without the key
      const ids: string[] = Array.isArray(d.lineage_ad_ids) ? d.lineage_ad_ids : [d.ad_id]
      const ads = { ...s.ads }
      const diedSeq = { ...s.diedSeq }
      for (const id of ids) {
        if (!ads[id]) continue
        ads[id] = {
          ...ads[id],
          status: 'vetoed',
          killed_by: 'human_veto',
          cause_of_death: `Vetoed by breeder: ${d.reason || 'no reason given'}`,
        }
        diedSeq[id] = ev.seq
      }
      s = {
        ...s,
        ads,
        diedSeq,
        humanLog: human(s, ev, `Vetoed lineage of ${name(s, d.ad_id)} (${ids.length} ad${ids.length === 1 ? '' : 's'})`, d.ad_id),
      }
      break
    }
    case 'human_rescue': {
      const diedSeq = { ...s.diedSeq }
      delete diedSeq[d.ad_id]
      s = {
        ...s,
        ads: patchAd(s, d.ad_id, { status: 'rescued', killed_by: null, cause_of_death: null }),
        diedSeq,
        humanLog: human(s, ev, `Rescued ${name(s, d.ad_id)}`, d.ad_id),
      }
      break
    }
    case 'human_lock_gene': {
      const locked = { ...s.brief.locked_genes }
      if (d.value === null || d.value === undefined || d.value === '') delete locked[d.gene]
      else locked[d.gene] = d.value
      s = {
        ...s,
        brief: { ...s.brief, locked_genes: locked },
        humanLog: human(s, ev, d.value == null || d.value === '' ? `Unlocked gene ${d.gene}` : `Locked ${d.gene} = “${d.value}”`),
      }
      break
    }
    case 'human_set_pressure': {
      const changed = d.changed ?? {}
      const desc = Object.entries(changed)
        .map(([k, v]) => `${k} → ${typeof v === 'number' ? Math.round(v * 100) / 100 : String(v)}`)
        .join(', ')
      s = {
        ...s,
        settings: { ...s.settings, ...(d.settings ?? {}) },
        humanLog: human(s, ev, `Settings: ${desc || 'updated'}`),
      }
      break
    }
    case 'human_approve':
      s = {
        ...s,
        status: s.status === 'awaiting_approval' ? 'running' : s.status,
        awaiting: null,
        generations: upsertGen(s.generations, d.generation, { status: 'approved' }),
        phase: 'selection',
        humanLog: human(s, ev, `Approved generation ${d.generation}`),
      }
      break
    case 'selection_done':
      s = {
        ...s,
        selection: {
          ...s.selection,
          [d.generation]: {
            ...(s.selection[d.generation] ?? {}),
            [d.island]: { elites: d.elites ?? [], parents: d.parents ?? [], culled: d.culled ?? [] },
          },
        },
      }
      break
    case 'ad_culled':
      s = {
        ...s,
        ads: patchAd(s, d.ad_id, { status: 'dead', killed_by: 'selection', cause_of_death: d.cause_of_death ?? null }),
        diedSeq: { ...s.diedSeq, [d.ad_id]: ev.seq },
      }
      break
    case 'generation_committed':
      s = {
        ...s,
        generations: upsertGen(s.generations, d.generation, {
          status: 'committed',
          commits: d.commits ?? {},
          ...(d.duration_s != null ? { duration_s: Number(d.duration_s) } : {}),
        }),
        genStats: { ...s.genStats, [d.generation]: d.stats ?? {} },
        phase: 'committed to gene bank',
      }
      break
    case 'asset_rendered': {
      const ad = s.ads[d.ad_id]
      if (ad && d.asset)
        s = {
          ...s,
          ads: patchAd(s, d.ad_id, { assets: [...ad.assets, d.asset], cost_usd: (ad.cost_usd ?? 0) + (d.asset.cost_usd ?? 0) }),
        }
      break
    }
    case 'cost_update': {
      const cat = d.category ?? 'llm'
      const items = [...s.costs.items, { seq: ev.seq, delta_usd: d.delta_usd ?? 0, item: d.item ?? '', category: cat }]
      s = {
        ...s,
        cost_usd_total: d.total_usd ?? s.cost_usd_total + (d.delta_usd ?? 0),
        costs: {
          total: d.total_usd ?? s.costs.total + (d.delta_usd ?? 0),
          byCategory: { ...s.costs.byCategory, [cat]: (s.costs.byCategory[cat] ?? 0) + (d.delta_usd ?? 0) },
          items: items.length > 200 ? items.slice(-200) : items,
        },
      }
      break
    }
    case 'finals_started':
      s = { ...s, status: 'finals', finals: { ...EMPTY_FINALS, ...(d.finals ?? {}) }, phase: 'finals' }
      break
    case 'finals_exported':
      s = { ...s, exportedText: d.text ?? '' }
      break
    case 'finals_imported': {
      const rs: Reaction[] = d.reactions ?? []
      const reactions = { ...s.reactions }
      const ads = { ...s.ads }
      const byAd: Record<string, number[]> = {}
      // Mirrors state.py: simulated (TEST FIXTURE / synthetic) reactions are kept for display but never
      // become fitness.brox or mark brox as imported; each import replaces the previous per-ad mean.
      for (const r of rs) {
        reactions[r.ad_id] = [...(reactions[r.ad_id] ?? []), { ...r, importSeq: ev.seq }]
        if (!r.simulated && r.score != null && ads[r.ad_id]) (byAd[r.ad_id] ??= []).push(r.score)
      }
      for (const [id, scores] of Object.entries(byAd)) {
        if (!ads[id]) continue
        const kind = rs.find((r) => r.ad_id === id && !r.simulated)?.judge_kind ?? 'brox'
        const mean = scores.reduce((a, b) => a + b, 0) / scores.length
        ads[id] = { ...ads[id], fitness: { ...ads[id].fitness, [kind]: mean } }
      }
      s = {
        ...s,
        reactions,
        ads,
        finals: Object.keys(byAd).length
          ? { ...s.finals, brox_imported: true, brox_source: d.source ?? 'manual' }
          : s.finals,
      }
      break
    }
    case 'vote_cast':
      s = { ...s, finals: { ...s.finals, votes: { ...(d.votes ?? s.finals.votes) } } }
      break
    case 'run_finished':
      s = {
        ...s,
        status: 'finished',
        winnerId: d.winner_id ?? null,
        finishStats: d.stats ?? null,
        finals: { ...s.finals, voting_open: false },
        phase: 'finished',
      }
      break
    case 'genebank_query':
      s = {
        ...s,
        genebankQueries: [
          ...s.genebankQueries,
          { seq: ev.seq, name: d.name, cypher: d.cypher ?? '', rows: d.rows ?? [], ms: d.ms ?? 0, backend: d.backend },
        ].slice(-30),
      }
      break
    case 'log': {
      const logs = [...s.logs, { seq: ev.seq, level: d.level ?? 'info', message: d.message ?? '' }]
      s = { ...s, logs: logs.length > LOG_CAP ? logs.slice(-LOG_CAP) : logs }
      if (d.fatal === true) s.status = 'error' // mirrors state.py (CONTRACT §7)
      break
    }
    default:
      break
  }
  return s
}

export function reduceAll(events: Event[], runId = ''): RunState {
  const sorted = [...events].sort((a, b) => a.seq - b.seq)
  return sorted.reduce(reduce, initialState(runId))
}

// ------------------------------------------------------------------ selectors

export function adsOfGen(s: RunState, gen: number): Ad[] {
  const g = s.generations.find((x) => x.index === gen)
  const ids = g ? g.ad_ids : Object.values(s.ads).filter((a) => a.generation === gen).map((a) => a.id)
  return ids.map((id) => s.ads[id]).filter(Boolean)
}

export function islandsOf(s: RunState): string[] {
  if (s.brief.islands?.length) return s.brief.islands
  return Array.from(new Set(Object.values(s.ads).map((a) => a.island)))
}

export function childrenOf(s: RunState, id: string): Ad[] {
  return Object.values(s.ads).filter((a) => a.parents.includes(id))
}

export function isDeadish(ad: Ad): boolean {
  return ad.status === 'dead' || ad.status === 'vetoed'
}

/** Lineage path from an ad back to generation 0 (following the fittest parent). */
export function lineagePath(s: RunState, id: string): Ad[] {
  const out: Ad[] = []
  const seen = new Set<string>()
  let cur: Ad | undefined = s.ads[id]
  while (cur && !seen.has(cur.id)) {
    out.push(cur)
    seen.add(cur.id)
    const ps: Ad[] = cur.parents.map((p) => s.ads[p]).filter(Boolean)
    if (!ps.length) break
    ps.sort((a, b) => (b.fitness.mirofish ?? b.fitness.local_crowd ?? 0) - (a.fitness.mirofish ?? a.fitness.local_crowd ?? 0))
    cur = ps[0]
  }
  return out
}

/** Count of opinions collected (reactions + feed chatter). */
export function opinionsCount(s: RunState): number {
  return Object.values(s.reactions).reduce((n, rs) => n + rs.length, 0) + s.feed.length
}
