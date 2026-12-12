// Pure reducer: state = reduce(events). Identical for live and replay (CONTRACT §1, §5).
// Mirrors backend/state.py apply_event semantics, plus UI-only derived extras.
import type {
  Ad,
  BreederSettings,
  Brief,
  Event,
  Finals,
  CrossIdeaStats,
  Generation,
  GenerationStatus,
  JevAdVerdict,
  JevFeasibility,
  Lesson,
  Reaction,
  ResearchDossier,
  RunStatus,
  Twin,
  AdScripts,
  VideoScript,
} from '../types'
import { DEFAULT_BRIEF, DEFAULT_SETTINGS, EMPTY_FINALS, emptyDossier, ensembleFitness, emptyAdScripts } from '../types'

/** UI-only: live progress of one research query (research_started plan + research_query updates). */
export interface ResearchQuery {
  query_id: string
  island: string | null
  category: string
  query: string
  provider: string
  status: 'planned' | 'running' | 'done' | 'failed'
  results: number
  seq: number
}

export interface ResearchExtras {
  queries: Record<string, ResearchQuery>
  queryOrder: string[]
  /** seq at which each item arrived (for arrival animation) — keyed by source/finding id or competitor name|island */
  arrivedSeq: Record<string, number>
  counts: Record<string, number> | null
  note: string | null
  done: boolean
  startedSeq: number
  briefDerived: boolean
}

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
  /** CONTRACT §11: Jev failed for this island/generation, those ads keep crowd-only fitness */
  jev_fallback?: boolean
  island?: string
  generation?: number
  /** winner 20 s video ad progress (backend/render/video_ad.py) */
  winner_video?: { step?: string; done?: number; total?: number; script_id?: string }
  /** CONTRACT §13: winner video scripts progress (generation / scoring / voice) */
  scripts?: { step?: string; done?: number; total?: number }
}

/** UI-only (CONTRACT §10): one twin's reaction to one ad in this run (twin_reacted) */
export interface TwinReaction {
  ad_id: string
  score: number
  would: 'buy' | 'share' | 'ignore'
  quote: string
  seq: number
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
  research: ResearchDossier | null
  /** CONTRACT §9: lessons from OTHER runs loaded before research/seeding */
  prior_lessons: Lesson[]
  /** CONTRACT §9: lessons distilled from THIS run (lessons_learned) */
  lessons: Lesson[]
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
  researchUi: ResearchExtras
  crossIdeaStats: CrossIdeaStats
  priorLessonsInfo: { ms: number; backend: string; seq: number } | null
  lessonsCommit: string | null
  /** CONTRACT §10: the run's persistent crowd (crowd_assembled), twin id -> Twin */
  twins: Record<string, Twin>
  /** per island: how the crowd was assembled (reused from the gene bank vs new) */
  crowdInfo: Record<string, { reused: number; new: number; seq: number }>
  /** per ad: twin_reacted counts ("11 would buy · 5 would share · 4 ignored") */
  twinVotes: Record<string, { buy: number; share: number; ignore: number }>
  /** per twin: its reactions in this run (twin_reacted), twin id -> reactions */
  twinReactions: Record<string, TwinReaction[]>
  /** CONTRACT §12 (UI-only): feed-round attention per ad (feed_round): stops, shares,
   *  attention = (stops + 0.5*shares) / twins, plus where it was measured */
  attention: Record<string, { stops: number; shares: number; attention: number; island: string; generation: number; seq: number }>
  /** CONTRACT §11: Jev's research-gate verdict (jev_feasibility) — mirrors Run.jev_feasibility */
  jev_feasibility: JevFeasibility | null
  /** CONTRACT §11 (UI-only): Jev's per-ad verdicts (jev_scored), ad id -> verdict */
  jev: Record<string, JevAdVerdict>
  /** CONTRACT §13: winner video scripts per ad (scripts_generated / script_scored / script_selected / voice_matched / voiceover_rendered) */
  scripts: Record<string, AdScripts>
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
    research: null,
    prior_lessons: [],
    lessons: [],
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
    researchUi: { queries: {}, queryOrder: [], arrivedSeq: {}, counts: null, note: null, done: false, startedSeq: -1, briefDerived: false },
    crossIdeaStats: {},
    priorLessonsInfo: null,
    lessonsCommit: null,
    twins: {},
    crowdInfo: {},
    twinVotes: {},
    attention: {},
    twinReactions: {},
    jev_feasibility: null,
    jev: {},
    scripts: {},
  }
}

/** CONTRACT §13: patch run.scripts[ad_id] (created on first use). */
function patchScripts(s: RunState, adId: string, f: (x: AdScripts) => AdScripts): RunState {
  if (!adId) return s
  const cur = s.scripts[adId] ?? emptyAdScripts()
  return { ...s, scripts: { ...s.scripts, [adId]: f(cur) } }
}

function lessonList(x: unknown): Lesson[] {
  if (!Array.isArray(x)) return []
  const defaults: Omit<Lesson, 'id'> = {
    run_id: '',
    idea: '',
    island: null,
    polarity: 'works',
    text: '',
    wins: 0,
    total: 0,
    evidence_ad_ids: [],
    source: 'llm_distilled',
  }
  return x
    .filter((l): l is Lesson => !!l && typeof l === 'object' && typeof (l as Lesson).id === 'string')
    .map((l) => ({ ...defaults, ...l }))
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

function dossier(s: RunState): ResearchDossier {
  return s.research ?? emptyDossier(s.brief.idea)
}

function arrived(s: RunState, key: string, seq: number): RunState['researchUi'] {
  return { ...s.researchUi, arrivedSeq: { ...s.researchUi.arrivedSeq, [key]: seq } }
}

export function competitorKey(c: { name: string; island?: string | null }): string {
  return `${c.name}|${c.island ?? ''}`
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
      if (run.research && typeof run.research === 'object') s.research = { ...emptyDossier(), ...run.research }
      if (Array.isArray(run.generations) && run.generations.length) s.generations = run.generations
      if (run.ads && typeof run.ads === 'object') s.ads = { ...s.ads, ...run.ads }
      if (Array.isArray(run.prior_lessons) && run.prior_lessons.length) s.prior_lessons = lessonList(run.prior_lessons)
      if (Array.isArray(run.lessons) && run.lessons.length) s.lessons = lessonList(run.lessons)
      if (run.twins && typeof run.twins === 'object' && Object.keys(run.twins).length) s.twins = { ...s.twins, ...run.twins }
      if (run.jev_feasibility && typeof run.jev_feasibility === 'object') s.jev_feasibility = run.jev_feasibility
      if (run.scripts && typeof run.scripts === 'object') {
        const sc: Record<string, AdScripts> = {}
        for (const [k, v] of Object.entries(run.scripts as Record<string, Partial<AdScripts>>)) sc[k] = { ...emptyAdScripts(), ...v }
        s.scripts = { ...s.scripts, ...sc }
      }
      break
    }
    // ---------------------------------------------------------------- persistent crowd twins (CONTRACT §10 v4)
    case 'crowd_assembled': {
      const twins = { ...s.twins }
      for (const t of (Array.isArray(d.twins) ? d.twins : []) as Twin[]) if (t && t.id) twins[t.id] = t
      const island = String(d.island ?? '')
      s = {
        ...s,
        twins,
        crowdInfo: { ...s.crowdInfo, [island]: { reused: Number(d.reused ?? 0), new: Number(d.new ?? 0), seq: ev.seq } },
      }
      break
    }
    case 'twin_reacted': {
      const adId = String(d.ad_id ?? '')
      const w = d.would === 'buy' || d.would === 'share' ? d.would : 'ignore'
      const cur = s.twinVotes[adId] ?? { buy: 0, share: 0, ignore: 0 }
      const tid = String(d.twin_id ?? '')
      const tr: TwinReaction = { ad_id: adId, score: Number(d.score ?? 0), would: w, quote: String(d.quote ?? ''), seq: ev.seq }
      s = {
        ...s,
        twinVotes: { ...s.twinVotes, [adId]: { ...cur, [w]: cur[w as 'buy' | 'share' | 'ignore'] + 1 } },
        twinReactions: tid ? { ...s.twinReactions, [tid]: [...(s.twinReactions[tid] ?? []), tr] } : s.twinReactions,
      }
      break
    }
    case 'feed_round': {
      const picks = (Array.isArray(d.picks) ? d.picks : []) as { stop?: unknown; share?: unknown }[]
      const ids = (Array.isArray(d.ad_ids) ? d.ad_ids : []).map(String)
      const n = Number(d.n_twins ?? 0) || picks.length || 1
      const island = String(d.island ?? '')
      const generation = Number(d.generation ?? 0)
      const cnt: Record<string, { stops: number; shares: number }> = {}
      for (const id of ids) cnt[id] = { stops: 0, shares: 0 }
      for (const p of picks) {
        if (p && typeof p.stop === 'string' && p.stop) (cnt[p.stop] ??= { stops: 0, shares: 0 }).stops += 1
        if (p && typeof p.share === 'string' && p.share) (cnt[p.share] ??= { stops: 0, shares: 0 }).shares += 1
      }
      const attention = { ...s.attention }
      for (const [id, c] of Object.entries(cnt)) {
        attention[id] = { ...c, attention: (c.stops + 0.5 * c.shares) / n, island, generation, seq: ev.seq }
      }
      s = { ...s, attention }
      break
    }
    // ---------------------------------------------------------------- Jev, independent judge agent (CONTRACT §11)
    case 'jev_feasibility': {
      const v = d.verdict === 'pass' || d.verdict === 'rethink' ? d.verdict : 'concerns'
      s = {
        ...s,
        jev_feasibility: {
          score: Number(d.score ?? 0),
          verdict: v,
          reasons: Array.isArray(d.reasons) ? d.reasons.map(String) : [],
          risks: Array.isArray(d.risks) ? d.risks.map(String) : [],
          quote: String(d.quote ?? ''),
          model: String(d.model ?? ''),
          cost_usd: Number(d.cost_usd ?? 0),
        },
      }
      break
    }
    case 'jev_scored': {
      const adId = String(d.ad_id ?? '')
      const ad = s.ads[adId]
      if (ad) s = { ...s, ads: patchAd(s, adId, { fitness: { ...ad.fitness, ...(d.fitness ?? {}) } }) }
      const m = d.metrics ?? {}
      const verdict: JevAdVerdict = {
        ad_id: adId,
        island: String(d.island ?? ad?.island ?? ''),
        generation: Number(d.generation ?? ad?.generation ?? s.current_generation),
        score: Number(d.score ?? 0),
        metrics: {
          strategy_fit: Number(m.strategy_fit ?? 0),
          originality: Number(m.originality ?? 0),
          believability: Number(m.believability ?? 0),
          claim_risk: Number(m.claim_risk ?? 0),
        },
        quote: String(d.quote ?? ''),
        model: String(d.model ?? ''),
        seq: ev.seq,
      }
      s = { ...s, jev: { ...s.jev, [adId]: verdict }, phase: 'Jev judging' }
      break
    }
    // ---------------------------------------------------------------- cross-idea memory (CONTRACT §9 v3)
    case 'prior_lessons_loaded':
      s = {
        ...s,
        prior_lessons: lessonList(d.lessons),
        crossIdeaStats: d.cross_idea_stats && typeof d.cross_idea_stats === 'object' ? d.cross_idea_stats : {},
        priorLessonsInfo: { ms: Number(d.ms ?? 0), backend: String(d.backend ?? ''), seq: ev.seq },
      }
      break
    case 'lessons_learned':
      s = { ...s, lessons: lessonList(d.lessons), lessonsCommit: d.commit ?? null }
      break
    // ---------------------------------------------------------------- research phase (CONTRACT §8 v2)
    case 'research_started': {
      const idea: string = d.idea ?? s.brief.idea
      const queries: Record<string, ResearchQuery> = {}
      const order: string[] = []
      for (const q of (d.plan ?? []) as Record<string, unknown>[]) {
        const id = String(q.query_id ?? order.length)
        queries[id] = {
          query_id: id,
          island: (q.island as string | null) ?? null,
          category: String(q.category ?? ''),
          query: String(q.query ?? ''),
          provider: String(q.provider ?? d.provider ?? ''),
          status: 'planned',
          results: 0,
          seq: ev.seq,
        }
        order.push(id)
      }
      s = {
        ...s,
        status: 'researching',
        brief: { ...s.brief, idea, ...(Array.isArray(d.islands) && d.islands.length ? { islands: d.islands } : {}) },
        research: { ...emptyDossier(idea), ...(d.provider ? { provider: d.provider } : {}) },
        researchUi: { queries, queryOrder: order, arrivedSeq: {}, counts: null, note: null, done: false, startedSeq: ev.seq, briefDerived: false },
        phase: 'researching the market',
      }
      break
    }
    case 'research_query': {
      const id = String(d.query_id ?? '')
      if (!id) break
      const old = s.researchUi.queries[id]
      const q: ResearchQuery = {
        query_id: id,
        island: d.island ?? old?.island ?? null,
        category: d.category ?? old?.category ?? '',
        query: d.query ?? old?.query ?? '',
        provider: d.provider ?? old?.provider ?? '',
        status: d.status ?? old?.status ?? 'running',
        results: d.results ?? old?.results ?? 0,
        seq: ev.seq,
      }
      s = {
        ...s,
        researchUi: {
          ...s.researchUi,
          queries: { ...s.researchUi.queries, [id]: q },
          queryOrder: old ? s.researchUi.queryOrder : [...s.researchUi.queryOrder, id],
        },
      }
      break
    }
    case 'research_source': {
      if (!d.source) break
      const r = dossier(s)
      s = { ...s, research: { ...r, sources: [...r.sources, d.source] }, researchUi: arrived(s, d.source.id, ev.seq) }
      break
    }
    case 'research_finding': {
      if (!d.finding) break
      const r = dossier(s)
      const f = { source_ids: [], confidence: 0.6, dropped: false, ...d.finding }
      s = { ...s, research: { ...r, findings: [...r.findings, f] }, researchUi: arrived(s, f.id, ev.seq), phase: 'extracting findings' }
      break
    }
    case 'research_competitor': {
      if (!d.competitor) break
      const r = dossier(s)
      const c = { angle: '', source_ids: [], ...d.competitor }
      s = { ...s, research: { ...r, competitors: [...r.competitors, c] }, researchUi: arrived(s, 'cmp:' + competitorKey(c), ev.seq) }
      break
    }
    case 'research_profile': {
      const p = d.profile
      if (!p?.island) break
      const r = dossier(s)
      s = {
        ...s,
        research: { ...r, islands: { ...r.islands, [p.island]: { persona_hints: [], seasonal_context: '', cultural_notes: '', finding_ids: [], ...p } } },
        researchUi: arrived(s, 'profile:' + p.island, ev.seq),
        phase: 'synthesising island profiles',
      }
      break
    }
    case 'brief_derived':
      s = {
        ...s,
        brief: { ...s.brief, ...(d.brief ?? {}) },
        researchUi: { ...s.researchUi, briefDerived: true },
        phase: 'brief derived',
      }
      break
    case 'research_done': {
      const r = dossier(s)
      s = {
        ...s,
        research: {
          ...r,
          provider: d.provider ?? r.provider,
          fallback_used: !!d.fallback_used,
          cached: !!d.cached,
          credits_used: d.credits_used ?? r.credits_used,
          cost_usd: d.cost_usd ?? r.cost_usd,
          duration_s: d.duration_s ?? r.duration_s,
        },
        researchUi: { ...s.researchUi, counts: d.counts ?? null, note: d.note ?? null, done: true },
        phase: 'research done',
      }
      break
    }
    case 'research_awaiting_approval':
      s = { ...s, status: 'awaiting_research_approval', phase: 'awaiting the breeder (research gate)' }
      break
    case 'human_drop_finding': {
      const r = dossier(s)
      const f = r.findings.find((x) => x.id === d.finding_id)
      s = {
        ...s,
        research: { ...r, findings: r.findings.map((x) => (x.id === d.finding_id ? { ...x, dropped: true } : x)) },
        humanLog: human(s, ev, `Struck finding: “${f ? (f.text.length > 70 ? f.text.slice(0, 70) + '…' : f.text) : d.finding_id}”`),
      }
      break
    }
    case 'human_approve_research': {
      const r = dossier(s)
      s = {
        ...s,
        brief: { ...s.brief, ...(d.brief ?? {}) },
        research: { ...r, approved: true },
        status: 'running',
        phase: 'research approved',
        humanLog: human(s, ev, 'Approved research & derived brief'),
      }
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
        // a run that skipped the research gate (auto_approve_research) leaves 'researching' when gen 0 starts
        status: s.status === 'created' || s.status === 'researching' || s.status === 'awaiting_research_approval' ? 'running' : s.status,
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
        ads: { ...s.ads, [ad.id]: { ...ad, assets: ad.assets ?? [], fitness: ad.fitness ?? {}, inspired_by: ad.inspired_by ?? [], lessons_used: ad.lessons_used ?? [] } },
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
      const oldW = s.settings.jev_weight ?? 0.5
      s = {
        ...s,
        settings: { ...s.settings, ...(d.settings ?? {}) },
        humanLog: human(s, ev, `Settings: ${desc || 'updated'}`),
      }
      const newW = s.settings.jev_weight ?? 0.5
      if (newW !== oldW) {
        // mirrors state.py: re-weigh the ensemble of the current generation's Jev-scored ads
        const ads = { ...s.ads }
        for (const [id, a] of Object.entries(ads)) {
          const crowd = 'mirofish' in a.fitness ? a.fitness.mirofish : 'local_crowd' in a.fitness ? a.fitness.local_crowd : null
          if (a.generation === s.current_generation && crowd !== null && 'jev' in a.fitness) {
            ads[id] = { ...a, fitness: { ...a.fitness, ensemble: ensembleFitness(crowd, a.fitness.jev, newW) } }
          }
        }
        s = { ...s, ads }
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
      const line: LogLine = { seq: ev.seq, level: d.level ?? 'info', message: d.message ?? '' }
      if (d.jev_fallback === true) {
        line.jev_fallback = true
        if (d.island != null) line.island = String(d.island)
        if (d.generation != null) line.generation = Number(d.generation)
      }
      if (d.winner_video && typeof d.winner_video === 'object') line.winner_video = d.winner_video
      else if (d.winner_video === true) line.winner_video = {}
      if (d.scripts && typeof d.scripts === 'object' && !Array.isArray(d.scripts)) line.scripts = d.scripts
      else if (d.scripts === true) line.scripts = {}
      const logs = [...s.logs, line]
      s = { ...s, logs: logs.length > LOG_CAP ? logs.slice(-LOG_CAP) : logs }
      if (d.fatal === true) s.status = 'error' // mirrors state.py (CONTRACT §7)
      break
    }
    // ---------------------------------------------------------------- winner video scripts + voice (CONTRACT §13)
    case 'scripts_generated': {
      const incoming: VideoScript[] = Array.isArray(d.scripts) ? d.scripts : []
      s = patchScripts(s, d.ad_id, (x) => {
        // a re-generation (force) replaces scripts with the same id, keeps the rest
        const ids = new Set(incoming.map((sc) => sc.id))
        return { ...x, scripts: [...x.scripts.filter((sc) => !ids.has(sc.id)), ...incoming] }
      })
      break
    }
    case 'script_scored': {
      const score = d.score
      if (score?.script_id) s = patchScripts(s, d.ad_id, (x) => ({ ...x, scores: { ...x.scores, [score.script_id]: score } }))
      break
    }
    case 'script_selected':
      if (d.script_id)
        s = patchScripts(s, d.ad_id, (x) => ({
          ...x,
          selected: d.script_id,
          selected_by: d.by === 'human' ? 'human' : 'crowd+jev',
          selected_reason: d.reason ?? null,
        }))
      if (d.by === 'human') s = { ...s, humanLog: human(s, ev, `chose script ${d.script_id}`, d.ad_id) }
      break
    case 'voice_matched':
      if (d.script_id && d.choice) s = patchScripts(s, d.ad_id, (x) => ({ ...x, voice: { ...x.voice, [d.script_id]: d.choice } }))
      break
    case 'voiceover_rendered':
      if (d.script_id && d.asset) s = patchScripts(s, d.ad_id, (x) => ({ ...x, voiceovers: { ...x.voiceovers, [d.script_id]: d.asset } }))
      break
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

// ------------------------------------------------------------------ research selectors

export function isResearchPhase(status: RunStatus): boolean {
  return status === 'researching' || status === 'awaiting_research_approval'
}

/** Lessons an ad used, resolved from prior_lessons (then this run's lessons); unknown ids are skipped. */
export function lessonsUsedBy(s: RunState, ad: Ad): Lesson[] {
  const byId = new Map([...s.lessons, ...s.prior_lessons].map((l) => [l.id, l]))
  return (ad.lessons_used ?? []).map((id) => byId.get(id)).filter((l): l is Lesson => !!l)
}

/** Findings that inspired an ad, resolved from the dossier (unknown ids are skipped). */
export function inspirationsOf(s: RunState, ad: Ad) {
  const byId = new Map((s.research?.findings ?? []).map((f) => [f.id, f]))
  return (ad.inspired_by ?? []).map((id) => byId.get(id)).filter((f): f is NonNullable<typeof f> => !!f)
}
