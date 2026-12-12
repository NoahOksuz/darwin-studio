// HTTP helpers for every CONTRACT §4 route + the SSE hook shared by live and replay.
import { useCallback, useEffect, useRef, useState } from 'react'
import type { Brief, BreederSettings, Event, Finals, Lesson, Run } from './types'
import { initialState, reduce, type RunState } from './state/reducer'

export class ApiError extends Error {
  status: number
  body: unknown
  constructor(status: number, message: string, body: unknown) {
    super(message)
    this.status = status
    this.body = body
  }
}

/** Presenter token (only needed when the server sets DARWIN_ADMIN_TOKEN): open the UI once with ?token=… */
function presenterToken(): string | null {
  try {
    const q = new URLSearchParams(window.location.search).get('token')
    if (q) localStorage.setItem('darwin_token', q)
    return q || localStorage.getItem('darwin_token')
  } catch {
    return null
  }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const tok = method !== 'GET' ? presenterToken() : null
  if (tok) headers['X-Darwin-Token'] = tok
  const res = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  const ct = res.headers.get('content-type') ?? ''
  const parsed: unknown = ct.includes('application/json') ? await res.json().catch(() => null) : await res.text()
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`
    if (parsed && typeof parsed === 'object' && 'detail' in parsed) msg += `: ${JSON.stringify((parsed as { detail: unknown }).detail)}`
    else if (parsed && typeof parsed === 'object' && 'error' in parsed) msg += `: ${String((parsed as { error: unknown }).error)}`
    throw new ApiError(res.status, msg, parsed)
  }
  // a 200 with {ok:false} is still a failure (never show "approved" when nothing happened)
  if (parsed && typeof parsed === 'object' && (parsed as { ok?: unknown }).ok === false) {
    throw new ApiError(res.status, String((parsed as { error?: unknown }).error ?? 'request failed'), parsed)
  }
  return parsed as T
}

export interface Health {
  ok: boolean
  llm: 'anthropic' | 'mock' | string
  fal: boolean
  mirofish: boolean
  firecrawl: boolean
  genebank: 'turingdb' | 'memory' | string
  /** optional (newer backends): the research provider settings.research = 'auto' would use */
  research?: string
  /** backend field name (CONTRACT §8): what settings.research = 'auto' resolves to */
  research_provider?: string
}

/** Provider 'auto' will pick, from /api/health (CONTRACT §8 fallback chain). */
export function autoResearchProvider(h: Health | null): string | null {
  if (!h) return null
  if (h.research_provider && h.research_provider !== 'auto') return h.research_provider
  if (h.research && h.research !== 'auto') return h.research
  if (h.firecrawl && h.llm !== 'mock') return 'firecrawl'
  if (h.llm === 'anthropic') return 'claude_web_search'
  return 'synthetic'
}

export interface InsightRow {
  finding?: string
  text?: string
  category?: string
  island?: string | null
  wins?: number
  total?: number
  win_rate?: number
  [k: string]: unknown
}

export interface RunListItem {
  id: string
  status: string
  created_at: number
  product?: string
  'brief.product'?: string
  brief?: { product?: string }
  parent_run_id?: string | null
  recorded: boolean
}

export interface VoteCurrent {
  run_id: string | null
  open: boolean
  finalists: { label: string; headline: string; script: string; image_url?: string | null }[]
}

export interface GenebankDiff {
  a: string
  b: string
  genes: Record<string, { a_top: unknown[]; b_top: unknown[]; split: boolean }>
  cypher: string
  ms?: number
}

export interface GenebankQueryResult {
  cypher: string
  rows: Record<string, unknown>[]
  ms: number
  backend: string
}

// ---- gene bank graph (CONTRACT §9 v3)

export type GraphScope = 'all' | 'idea' | 'run'

export interface GraphNode {
  id: string
  type: string
  label: string
  props: Record<string, unknown>
}

export interface GraphEdge {
  source: string
  target: string
  type: string
  /** CONTRACT §10: optional edge properties (REACTED_TO: {score, would, run_id}) */
  props?: Record<string, unknown>
}

export interface GenebankGraph {
  nodes: GraphNode[]
  edges: GraphEdge[]
  cypher: string
  ms: number
  backend: string
  counts: Record<string, number>
  /** frontend only: true when this came from src/dev/graphFixture.json */
  fixture?: boolean
}

/** A lesson row from /api/genebank/lessons (a Lesson; extra keys tolerated). */
export type LessonRow = Lesson & { [k: string]: unknown }

const enc = encodeURIComponent

export const api = {
  health: () => req<Health>('GET', '/api/health'),
  defaults: () => req<{ brief: Brief; settings: BreederSettings }>('GET', '/api/defaults'),
  /** v2: the brief is idea-only ({idea, islands, population_per_island, generations}); research derives the rest */
  createRun: (brief: Partial<Brief>, settings: Partial<BreederSettings>) =>
    req<{ run_id: string }>('POST', '/api/runs', { brief, settings }),
  listRuns: () => req<RunListItem[]>('GET', '/api/runs'),
  runState: (id: string) => req<Run>('GET', `/api/runs/${enc(id)}/state`),
  start: (id: string) => req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/start`),
  approve: (id: string, reason?: string) => req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/approve`, { reason }),
  veto: (id: string, ad_id: string, reason: string) =>
    req<{ ok: boolean; vetoed: string[] }>('POST', `/api/runs/${enc(id)}/veto`, { ad_id, reason }),
  rescue: (id: string, ad_id: string, reason: string) =>
    req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/rescue`, { ad_id, reason }),
  lockGene: (id: string, gene: string, value: string | null, reason: string) =>
    req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/lock_gene`, { gene, value, reason }),
  settings: (id: string, settings: Partial<BreederSettings>, reason: string) =>
    req<{ ok: boolean; settings: BreederSettings }>('POST', `/api/runs/${enc(id)}/settings`, { settings, reason }),
  fork: (id: string, generation: number, reason: string) =>
    req<{ run_id: string }>('POST', `/api/runs/${enc(id)}/fork`, { generation, reason }),
  render: (id: string, ad_ids?: string[], confirm_over_budget?: boolean) =>
    req<{ ok: boolean; estimated_usd: number }>('POST', `/api/runs/${enc(id)}/render`, { ad_ids, confirm_over_budget }),
  /** use_script (default true): build it from the ad's selected script (§13); false = the storyboard path */
  winnerVideo: (id: string, opts?: { ad_id?: string; force?: boolean; confirm_over_budget?: boolean; use_script?: boolean }) =>
    req<{ ok: boolean; cached?: boolean; estimated_usd: number; url?: string; script_id?: string | null }>('POST', `/api/runs/${enc(id)}/winner/video`, opts ?? {}),
  winnerVideoStatus: (id: string) =>
    req<{ ok: boolean; ad_id: string | null; cached: boolean; running: boolean; fal: boolean; enabled: boolean; estimated_usd: number; url: string | null }>(
      'GET',
      `/api/runs/${enc(id)}/winner/video`,
    ),
  // ---- winner video scripts + voice (CONTRACT §13)
  /** starts generation + scoring + voice matching in the background; default ad = the winner */
  generateScripts: (id: string, opts?: { ad_id?: string; n?: number; force?: boolean }) =>
    req<{ ok: boolean; ad_id: string }>('POST', `/api/runs/${enc(id)}/winner/scripts`, opts ?? {}),
  /** human override: script_selected by "human", then the voice is re-matched and the voice-over rendered */
  selectScript: (id: string, body: { ad_id: string; script_id: string; reason: string }) =>
    req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/winner/scripts/select`, body),
  finals: (id: string) => req<{ finals: Finals }>('POST', `/api/runs/${enc(id)}/finals`),
  exportFinals: (id: string, format: 'text' | 'csv') =>
    req<string>('GET', `/api/runs/${enc(id)}/finals/export?format=${format}`),
  exportUrl: (id: string, format: 'text' | 'csv') => `/api/runs/${enc(id)}/finals/export?format=${format}`,
  importFinals: (id: string, text: string) =>
    req<{ reactions: number }>('POST', `/api/runs/${enc(id)}/finals/import`, { text }),
  finish: (id: string) => req<{ winner_id: string }>('POST', `/api/runs/${enc(id)}/finish`),
  voteCurrent: () => req<VoteCurrent>('GET', '/api/vote/current'),
  vote: (label: string, voter_id: string) =>
    req<{ ok: boolean; votes: Record<string, number> }>('POST', '/api/vote', { label, voter_id }),
  priors: (island: string) =>
    req<Record<string, { value: string; win_rate: number; n: number }[]>>('GET', `/api/genebank/priors?island=${enc(island)}`),
  diff: (run_id: string, a: string, b: string) =>
    req<GenebankDiff>('GET', `/api/genebank/diff?run_id=${enc(run_id)}&a=${enc(a)}&b=${enc(b)}`),
  /** run_id: the run being viewed — the query is recorded only there (and never into a finished run) */
  query: (name: string, cypher?: string, run_id?: string) =>
    req<GenebankQueryResult>('POST', '/api/genebank/query', { name, cypher, run_id }),
  // ---- research (CONTRACT §8 v2)
  dropFinding: (id: string, finding_id: string, reason: string) =>
    req<{ ok: boolean }>('POST', `/api/runs/${enc(id)}/research/drop_finding`, { finding_id, reason }),
  approveResearch: (id: string, briefPatch: Partial<Brief> | undefined, reason: string) =>
    req<{ ok: boolean; brief: Brief }>('POST', `/api/runs/${enc(id)}/research/approve`, { brief: briefPatch, reason }),
  // ---- cross-idea memory (CONTRACT §9 v3)
  genebankGraph: (scope: GraphScope, runId?: string, limit?: number) => {
    const q = new URLSearchParams({ scope })
    if (runId) q.set('run_id', runId)
    if (limit) q.set('limit', String(limit))
    return req<GenebankGraph>('GET', `/api/genebank/graph?${q}`)
  },
  genebankLessons: async (island?: string): Promise<LessonRow[]> => {
    const r = await req<LessonRow[] | { lessons: LessonRow[] }>('GET', `/api/genebank/lessons${island ? `?island=${enc(island)}` : ''}`)
    return Array.isArray(r) ? r : (r?.lessons ?? [])
  },
  insights: (island?: string) =>
    req<InsightRow[]>('GET', `/api/genebank/insights${island ? `?island=${enc(island)}` : ''}`),
}

/** CONTRACT §13 named exports (same calls as api.generateScripts / api.selectScript). */
export const generateScripts = (runId: string, opts?: { ad_id?: string; n?: number; force?: boolean }) => api.generateScripts(runId, opts)
export const selectScript = (runId: string, body: { ad_id: string; script_id: string; reason: string }) => api.selectScript(runId, body)

export function errText(e: unknown): string {
  if (e instanceof ApiError) return e.message
  if (e instanceof Error) return e.message
  return String(e)
}

// ------------------------------------------------------------------ stream hook

export type StreamMode = 'live' | 'replay' | 'fixture'

export interface RunStream {
  state: RunState
  connected: boolean
  done: boolean
  error: string | null
  restart: () => void
}

/**
 * Builds RunState from the event stream. live: /api/runs/{id}/events ; replay: /api/runs/{id}/replay?speed=N ;
 * fixture: plays src/dev/fixture.jsonl locally (no backend). Dedupes by seq and reconnects from lastSeq+1.
 */
export function useRunStream(runId: string, mode: StreamMode, speed: number): RunStream {
  const [state, setState] = useState<RunState>(() => initialState(runId))
  const [connected, setConnected] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [epoch, setEpoch] = useState(0)

  const stateRef = useRef<RunState>(state)
  const queue = useRef<Event[]>([])
  const flushTimer = useRef<number | null>(null)

  const flush = useCallback(() => {
    flushTimer.current = null
    if (!queue.current.length) return
    const evs = queue.current.sort((a, b) => a.seq - b.seq)
    queue.current = []
    let s = stateRef.current
    for (const ev of evs) s = reduce(s, ev)
    stateRef.current = s
    setState(s)
  }, [])

  const push = useCallback(
    (ev: Event) => {
      queue.current.push(ev)
      if (flushTimer.current == null) flushTimer.current = window.setTimeout(flush, 80)
    },
    [flush],
  )

  const restart = useCallback(() => {
    const fresh = initialState(runId)
    stateRef.current = fresh
    queue.current = []
    setState(fresh)
    setDone(false)
    setEpoch((e) => e + 1)
  }, [runId])

  // reset when the run changes
  useEffect(() => {
    const fresh = initialState(runId)
    stateRef.current = fresh
    queue.current = []
    setState(fresh)
    setDone(false)
  }, [runId, mode])

  useEffect(() => {
    let cancelled = false
    let es: EventSource | null = null
    let retry: number | null = null
    let ended = false
    const timers: number[] = []

    if (mode === 'fixture') {
      setConnected(true)
      Promise.all([import('./dev/fixture.jsonl?raw'), import('./dev/scriptsFixture.jsonl?raw')]).then(([m, sm]) => {
        if (cancelled) return
        const parse = (raw: string) =>
          raw
            .split('\n')
            .filter((l) => l.trim())
            .map((l) => JSON.parse(l) as Event)
        const evs: Event[] = parse(m.default as string)
        // CONTRACT §13 fixture: the winner's 10 video scripts + voice, appended after the run (seqs renumbered)
        const lastSeq = evs.reduce((mx, e) => Math.max(mx, e.seq), -1)
        for (const e of parse(sm.default as string)) evs.push({ ...e, seq: lastSeq + 1 + e.seq })
        const from = stateRef.current.lastSeq + 1
        let t = 0
        let prevTs: number | null = null
        for (const ev of evs) {
          if (ev.seq < from) continue
          const gap = prevTs == null ? 0 : Math.min(2, Math.max(0, ev.ts - prevTs)) / Math.max(speed, 0.1)
          prevTs = ev.ts
          t += gap * 1000
          timers.push(window.setTimeout(() => !cancelled && push(ev), t))
        }
        timers.push(window.setTimeout(() => !cancelled && setDone(true), t + 200))
      })
      return () => {
        cancelled = true
        timers.forEach((x) => clearTimeout(x))
      }
    }

    const open = () => {
      if (cancelled) return
      const lastQueued = queue.current.reduce((m, e) => Math.max(m, e.seq), -1)
      const fromSeq = Math.max(0, stateRef.current.lastSeq + 1, lastQueued + 1)
      const url =
        mode === 'live'
          ? `/api/runs/${encodeURIComponent(runId)}/events?from_seq=${fromSeq}`
          : `/api/runs/${encodeURIComponent(runId)}/replay?speed=${speed}&from_seq=${fromSeq}`
      es = new EventSource(url)
      if (mode === 'replay') {
        // the replay endpoint ends with a named 'end' event: the whole log has been sent — stop here
        es.addEventListener('end', () => {
          ended = true
          es?.close()
          es = null
          setConnected(false)
          setDone(true)
        })
      }
      es.onopen = () => {
        setConnected(true)
        setError(null)
      }
      es.onmessage = (msg) => {
        try {
          const ev = JSON.parse(msg.data) as Event
          if (typeof ev.seq !== 'number') return
          push(ev)
          if (ev.type === 'run_finished' && mode === 'replay') setDone(true)
        } catch {
          /* ignore malformed */
        }
      }
      es.onerror = () => {
        es?.close()
        es = null
        setConnected(false)
        if (cancelled || ended) return
        // replay streams end by closing; stop once we have the whole log
        if (mode === 'replay' && stateRef.current.status === 'finished') {
          setDone(true)
          return
        }
        setError('stream disconnected — reconnecting…')
        retry = window.setTimeout(open, 1500)
      }
    }
    open()
    return () => {
      cancelled = true
      es?.close()
      if (retry) clearTimeout(retry)
    }
  }, [runId, mode, speed, epoch, push])

  useEffect(
    () => () => {
      if (flushTimer.current) clearTimeout(flushTimer.current)
    },
    [],
  )

  return { state, connected, done, error, restart }
}

export function voterId(): string {
  const k = 'darwin_voter_id'
  let v = localStorage.getItem(k)
  if (!v) {
    v = 'v_' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36)
    localStorage.setItem(k, v)
  }
  return v
}
