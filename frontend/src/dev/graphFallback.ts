// Dev fallback for the gene bank graph (CONTRACT §9): used when the request fails in dev, or with ?fixture=1.
import type { GenebankGraph, GraphScope, LessonRow } from '../api'

export function wantFixture(): boolean {
  try {
    return new URLSearchParams(window.location.search).get('fixture') === '1'
  } catch {
    return false
  }
}

export const canFallBack = (): boolean => import.meta.env.DEV || wantFixture()

async function load(): Promise<GenebankGraph> {
  const m = await import('./graphFixture.json')
  return (m.default ?? m) as unknown as GenebankGraph
}

/** Mimics the backend scopes on the fixture: run = the run's nodes + 1 hop, idea = every run of the same idea. */
export async function fixtureGraph(scope: GraphScope, runId?: string): Promise<GenebankGraph> {
  const g = await load()
  let keep: Set<string>
  if (scope === 'all' || !runId) keep = new Set(g.nodes.map((n) => n.id))
  else {
    let runs = [runId]
    if (scope === 'idea') {
      const ideaOf = (rid: string) => g.edges.find((e) => e.type === 'EXPLORES' && e.source === `Run:${rid}`)?.target
      const idea = ideaOf(runId)
      runs = g.nodes.filter((n) => n.type === 'Run' && ideaOf(String(n.props.run_id)) === idea).map((n) => String(n.props.run_id))
    }
    const rs = new Set(runs)
    const core = new Set(g.nodes.filter((n) => rs.has(String(n.props.run_id ?? ''))).map((n) => n.id))
    keep = new Set(core)
    for (const e of g.edges) {
      if (core.has(e.source)) keep.add(e.target)
      if (core.has(e.target)) keep.add(e.source)
    }
  }
  const nodes = g.nodes.filter((n) => keep.has(n.id))
  const edges = g.edges.filter((e) => keep.has(e.source) && keep.has(e.target))
  const counts: Record<string, number> = {}
  for (const n of nodes) counts[n.type] = (counts[n.type] ?? 0) + 1
  return { ...g, nodes, edges, counts, fixture: true, ms: g.ms + Math.round(Math.random() * 10) }
}

export async function fixtureLessons(): Promise<LessonRow[]> {
  const g = await load()
  return g.nodes.filter((n) => n.type === 'Lesson').map((n) => n.props as unknown as LessonRow)
}
