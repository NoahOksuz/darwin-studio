// Gene bank tab (CONTRACT §9 v3): the ONE shared TuringDB graph, growing with every run of every idea.
// "Evolution forgets. Our studio doesn't."
import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, errText, type GenebankGraph, type GraphNode, type GraphScope, type LessonRow } from '../api'
import { useRun } from '../state/context'
import { crowdFitness, jevScore10, type Lesson } from '../types'
import type { RunState } from '../state/reducer'
import { useAction } from '../components/useAction'
import { dot2 } from '../components/dna'
import { islandColor } from '../theme'
import { LessonCard } from '../components/bits'
import { EDGE_STYLE, WOULD_COLOR, ForceGraph, LESSON_FAILS, NODE_TYPES, TYPE_COLOR, TYPE_HINT, nodeColor, ownedBy } from '../components/ForceGraph'
import { canFallBack, fixtureGraph, fixtureLessons, wantFixture } from '../dev/graphFallback'

const SCOPES: [GraphScope, string][] = [
  ['run', 'This run'],
  ['idea', 'This idea'],
  ['all', 'All ideas'],
]
const LIMIT = 400

/** Ad id behind an Ad node (props.ad_id, props.id, or the id after "Ad:"). */
export function adIdOf(n: GraphNode): string {
  return String(n.props.ad_id ?? n.props.id ?? n.id.replace(/^Ad:/, ''))
}
function lessonIdOf(n: GraphNode): string {
  return String(n.props.id ?? n.props.lid ?? n.id.replace(/^Lesson:/, ''))
}

export function GenebankScreen() {
  const { state, runId, mode, openAd } = useRun()
  const [scope, setScope] = useState<GraphScope>('all')
  const [graph, setGraph] = useState<GenebankGraph | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [showCypher, setShowCypher] = useState(false)
  const [lessons, setLessons] = useState<LessonRow[]>([])
  const [refreshKey, setRefreshKey] = useState(0)
  const [fitKey, setFitKey] = useState(0)
  const useFixture = mode === 'fixture' || wantFixture()

  // live runs: refetch when the bank changes (a generation commit or new lessons)
  const committed = state.generations.filter((g) => g.status === 'committed').length
  const liveKey = mode === 'live' ? `${committed}|${state.lessons.length}|${state.status === 'finished'}` : ''

  useEffect(() => {
    let dead = false
    setLoading(true)
    const getGraph = useFixture
      ? fixtureGraph(scope, runId)
      : api.genebankGraph(scope, runId, LIMIT).catch((e) => {
          if (canFallBack()) {
            console.warn('genebank graph failed, using the dev fixture:', e)
            return fixtureGraph(scope, runId)
          }
          throw e
        })
    getGraph
      .then((g) => {
        if (dead) return
        setGraph({ ...g, nodes: g.nodes ?? [], edges: g.edges ?? [], counts: g.counts ?? {} })
        setError(null)
      })
      .catch((e) => !dead && setError(errText(e)))
      .finally(() => !dead && setLoading(false))
    const getLessons = useFixture
      ? fixtureLessons()
      : api.genebankLessons().catch((e) => {
          if (canFallBack()) return fixtureLessons()
          throw e
        })
    getLessons.then((ls) => !dead && setLessons(ls)).catch(() => !dead && setLessons([]))
    return () => {
      dead = true
    }
  }, [scope, runId, refreshKey, useFixture, liveKey])

  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const n of graph?.nodes ?? []) c[n.type] = (c[n.type] ?? 0) + 1
    return c
  }, [graph])
  const types = useMemo(() => {
    const extra = Object.keys(counts).filter((t) => !(NODE_TYPES as readonly string[]).includes(t))
    return [...NODE_TYPES.filter((t) => counts[t]), ...extra]
  }, [counts])
  const edgeTypes = useMemo(() => {
    const c: Record<string, number> = {}
    for (const e of graph?.edges ?? []) c[e.type] = (c[e.type] ?? 0) + 1
    return Object.entries(c).sort((a, b) => b[1] - a[1])
  }, [graph])
  const ownCount = useMemo(() => (graph?.nodes ?? []).filter((n) => ownedBy(n, runId)).length, [graph, runId])

  const toggle = (t: string) =>
    setHidden((h) => {
      const n = new Set(h)
      if (n.has(t)) n.delete(t)
      else n.add(t)
      return n
    })
  const solo = (t: string) => setHidden(new Set(types.filter((x) => x !== t && x !== 'Run' && x !== 'Idea')))

  // lessons list: bank + this run's events (works offline and mid-run)
  const thisRunIds = useMemo(() => new Set(state.lessons.map((l) => l.id)), [state.lessons])
  const allLessons: Lesson[] = useMemo(() => {
    const m = new Map<string, Lesson>()
    for (const l of [...lessons, ...state.prior_lessons, ...state.lessons]) if (l?.id && !m.has(l.id)) m.set(l.id, l)
    return [...m.values()].sort((a, b) => (b.total ? b.wins / b.total : 0) * Math.log2(2 + b.total) - (a.total ? a.wins / a.total : 0) * Math.log2(2 + a.total))
  }, [lessons, state.prior_lessons, state.lessons])
  const isThisRun = (l: Lesson) => thisRunIds.has(l.id) || l.run_id === runId
  const works = allLessons.filter((l) => l.polarity !== 'fails')
  const fails = allLessons.filter((l) => l.polarity === 'fails')

  const nodeById = useMemo(() => new Map((graph?.nodes ?? []).map((n) => [n.id, n])), [graph])
  const lessonNode = useCallback(
    (id: string) => (graph?.nodes ?? []).find((n) => n.type === 'Lesson' && lessonIdOf(n) === id)?.id ?? null,
    [graph],
  )
  const selected = selectedId ? nodeById.get(selectedId) ?? null : null
  const selectedLessonId = selected?.type === 'Lesson' ? lessonIdOf(selected) : null
  const usedCount = (graph?.edges ?? []).filter((e) => e.type === 'USED_LESSON').length

  return (
    <div className="gb">
      <div className="gb-head">
        <div className="col" style={{ gap: '0.1rem' }}>
          <span className="mono-meta">The gene bank · one shared graph, every run of every idea</span>
          <h1 className="sentence">Evolution forgets. The studio doesn't.</h1>
        </div>
        <span className="spacer" />
        <div className="col" style={{ gap: '0.4rem', alignItems: 'flex-end' }}>
          <div className="row wrap" style={{ justifyContent: 'flex-end' }}>
            {graph && (
              <span className={'gb-backend ' + (graph.backend === 'turingdb' ? 'turing' : 'mem')} title="graph backend">
                {graph.backend === 'turingdb' ? 'TuringDB' : graph.backend || 'unknown'}
              </span>
            )}
            {graph?.fixture && <span className="pill warn" title="the request failed in dev or ?fixture=1 — showing src/dev/graphFixture.json">DEV FIXTURE</span>}
            {graph && (
              <span className="gb-stat">
                <b>{graph.nodes.length}</b> nodes · <b>{graph.edges.length}</b> edges · <b>{Math.round(graph.ms)}</b> ms
              </span>
            )}
            <div className="seg">
              {SCOPES.map(([k, l]) => (
                <button key={k} className={'sm' + (scope === k ? ' on' : '')} onClick={() => (setScope(k), setSelectedId(null))}>
                  {l}
                </button>
              ))}
            </div>
            <button className="sm" onClick={() => setFitKey((k) => k + 1)} title="fit the graph to the view">
              Fit
            </button>
            <button className="sm" onClick={() => setRefreshKey((k) => k + 1)} disabled={loading}>
              {loading ? 'Loading…' : 'Refresh'}
            </button>
          </div>
        </div>
      </div>

      <div className="gb-legend">
        {types.map((t) => {
          const off = hidden.has(t)
          const c = t === 'Lesson' ? undefined : TYPE_COLOR[t] ?? '#9A93A8'
          return (
            <button
              key={t}
              className={'gb-chip' + (off ? ' off' : '')}
              onClick={() => toggle(t)}
              onDoubleClick={() => solo(t)}
              title={`${TYPE_HINT[t] ?? t} — click to hide/show, double-click to solo`}
            >
              {t === 'Lesson' ? (
                <span className="sw diamond" style={{ background: `linear-gradient(135deg, ${TYPE_COLOR.Lesson} 50%, ${LESSON_FAILS} 50%)` }} />
              ) : t === 'Ad' ? (
                <span className="sw" style={{ background: `conic-gradient(${islandColor('UK')} 0 33%, ${islandColor('Japan')} 0 66%, ${islandColor('US')} 0)` }} />
              ) : (
                <span className={'sw' + (t === 'Gene' || t === 'Verdict' ? ' sq' : t === 'Island' ? ' ring' : '')} style={t === 'Island' ? { borderColor: c } : { background: c }} />
              )}
              {t}
              <b>{counts[t] ?? 0}</b>
            </button>
          )
        })}
        {hidden.size > 0 && (
          <button className="sm ghost" onClick={() => setHidden(new Set())}>
            show all
          </button>
        )}
        <span className="spacer" />
        {ownCount > 0 && (
          <span className="tiny muted">
            <span className="gb-own-dot" /> this run: {ownCount} nodes
          </span>
        )}
        {usedCount > 0 && (
          <span className="tiny" style={{ color: EDGE_STYLE.USED_LESSON.color }}>
            ⟿ {usedCount} lessons re-used across runs
          </span>
        )}
      </div>

      <div className="gb-body">
        <div className="gb-graph panel">
          {error && !graph && (
            <div className="empty">
              The gene bank is unreachable.
              <div className="small error" style={{ marginTop: '0.6rem' }}>
                {error}
              </div>
            </div>
          )}
          {graph && graph.nodes.length === 0 && <div className="empty gb-overlay">The gene bank is empty — run an idea to plant its first memories.</div>}
          {graph && (
            <ForceGraph
              nodes={graph.nodes}
              edges={graph.edges}
              runId={runId}
              hiddenTypes={hidden}
              selectedId={selectedId}
              onSelect={setSelectedId}
              fitKey={fitKey}
            />
          )}
          {error && graph && <div className="gb-err small error">refresh failed: {error}</div>}
          <div className="gb-edges">
            {edgeTypes.map(([t, n]) => {
              const st = EDGE_STYLE[t]
              if (t === 'REACTED_TO')
                return (
                  <span key={t} className="gb-edge" style={{ gap: '0.45rem' }} title={`${n} twin reactions (simulated twins), coloured by what the twin would do`}>
                    REACTED_TO:
                    {Object.entries(WOULD_COLOR).map(([w, c]) => (
                      <span key={w} className="row" style={{ gap: '0.2rem' }}>
                        <svg width="16" height="8">
                          <line x1="1" y1="4" x2="15" y2="4" stroke={c} strokeWidth={1.6} />
                        </svg>
                        {w}
                      </span>
                    ))}
                  </span>
                )
              return (
                <span key={t} className="gb-edge" title={`${n} edges`}>
                  <svg width="26" height="8">
                    <line x1="1" y1="4" x2="25" y2="4" stroke={st?.color ?? '#9A93A8'} strokeWidth={Math.max(1.2, st?.width ?? 1)} strokeDasharray={st?.dash?.join(' ')} opacity={Math.min(1, (st?.alpha ?? 0.3) + 0.35)} />
                  </svg>
                  {t}
                </span>
              )
            })}
          </div>
          {graph?.cypher && (
            <div className={'gb-cypher' + (showCypher ? ' open' : '')}>
              <button className="sm ghost" onClick={() => setShowCypher((x) => !x)}>
                {showCypher ? '▾' : '▸'} Cypher
              </button>
              {showCypher && <pre className="mono">{graph.cypher}</pre>}
            </div>
          )}
        </div>

        <aside className="gb-side">
          {selected && (
            <NodePanel
              node={selected}
              onClose={() => setSelectedId(null)}
              inRun={selected.type === 'Ad' && !!state.ads[adIdOf(selected)]}
              onOpenAd={() => openAd(adIdOf(selected))}
              degree={(graph?.edges ?? []).filter((e) => e.source === selected.id || e.target === selected.id).length}
            />
          )}
          <div className="gb-lessons">
            <div className="row" style={{ alignItems: 'baseline' }}>
              <h2 style={{ fontSize: '1.5rem' }}>Lessons</h2>
              <span className="spacer" />
              <span className="tiny faint">{allLessons.length} across all runs</span>
            </div>
            <div className="tiny muted">
              <span className="sim-tag">SIM</span> simulated-crowd evidence — learned from simulations, not from real people.
            </div>
            {allLessons.length === 0 && <div className="faint small">No lessons yet — they are distilled when a run finishes evolving.</div>}
            {[
              ['What works', works],
              ['What fails', fails],
            ].map(([title, list]) =>
              (list as Lesson[]).length ? (
                <div key={title as string} className="col" style={{ gap: '0.45rem' }}>
                  <div className="caps" style={{ color: title === 'What works' ? 'var(--ok)' : 'var(--danger)' }}>
                    {title as string} · {(list as Lesson[]).length}
                  </div>
                  {(list as Lesson[]).map((l) => {
                    const nid = lessonNode(l.id)
                    return (
                      <LessonCard
                        key={l.id}
                        lesson={l}
                        thisRun={isThisRun(l)}
                        active={selectedLessonId === l.id}
                        onClick={nid ? () => setSelectedId(nid) : undefined}
                      />
                    )
                  })}
                </div>
              ) : null,
            )}
          </div>
        </aside>
      </div>
      <CrowdVsJev />
    </div>
  )
}

/** CONTRACT §11 named query crowd_vs_jev: ads where the simulated crowd and Jev disagree most. */
type CvRow = { ad_id?: string; headline?: string; island?: string; generation?: number; crowd?: number; jev?: number; gap?: number; jev_quote?: string; fate?: string }
function localCrowdVsJev(state: RunState): CvRow[] {
  return Object.values(state.ads)
    .map((a) => ({ a, c: crowdFitness(a), j: jevScore10(a) }))
    .filter((x) => x.c != null && x.j != null)
    .map(({ a, c, j }) => ({ ad_id: a.id, headline: a.headline, island: a.island, generation: a.generation, crowd: c!, jev: j!, gap: Math.round(Math.abs(c! - j! / 10) * 1000) / 1000, jev_quote: state.jev[a.id]?.quote, fate: a.status }))
    .sort((x, y) => y.gap - x.gap)
    .slice(0, 25)
}
function CrowdVsJev() {
  const { state, runId, mode, openAd } = useRun()
  const act = useAction()
  const [res, setRes] = useState<{ rows: CvRow[]; ms: number; backend: string; cypher: string; local?: boolean } | null>(null)
  const run = () =>
    act.run(async () => {
      try {
        if (mode === 'fixture') throw new Error('fixture')
        const r = await api.query('crowd_vs_jev', undefined, runId)
        setRes({ rows: r.rows as CvRow[], ms: r.ms, backend: r.backend, cypher: r.cypher })
      } catch (e) {
        if (!(mode === 'fixture' || canFallBack())) throw e
        setRes({ rows: localCrowdVsJev(state), ms: 0, backend: 'computed locally from this run (dev fixture)', cypher: '', local: true })
      }
    })
  const num = (x: unknown) => (typeof x === 'number' ? x : typeof x === 'string' && x.trim() ? Number(x) : null)
  return (
    <div className="panel col">
      <div className="row wrap" style={{ alignItems: 'baseline' }}>
        <h3>Crowd vs Jev</h3>
        <span className="small muted">ads where the simulated crowd and Jev, the independent judge, disagree most — across the gene bank</span>
        <span className="spacer" />
        <button className="primary" disabled={act.busy} onClick={run}>
          {act.busy ? 'Querying…' : 'Run crowd_vs_jev'}
        </button>
      </div>
      {act.error && <div className="error">{act.error}</div>}
      {res && (
        <>
          <div className="row small">
            <span className={'pill ' + (res.local ? 'warn' : 'ok')}>{res.backend || 'gene bank'}</span>
            {!res.local && <span className="muted">{res.ms.toFixed(1)} ms in bank</span>}
            <span className="muted">
              <span className="sim-tag">SIM</span> both judges are AI — crowd 0–1, Jev 0–10, gap = |crowd − Jev/10|
            </span>
          </div>
          {res.rows.length === 0 ? (
            <div className="faint small">No ads scored by both judges yet.</div>
          ) : (
            <table className="rows cv-table">
              <thead>
                <tr>
                  <th>Headline</th>
                  <th>Island</th>
                  <th>Crowd</th>
                  <th>Jev</th>
                  <th>Gap</th>
                </tr>
              </thead>
              <tbody>
                {res.rows.map((r, i) => {
                  const inRun = !!(r.ad_id && state.ads[r.ad_id])
                  const c = num(r.crowd)
                  const j = num(r.jev)
                  const g = num(r.gap)
                  return (
                    <tr key={(r.ad_id ?? '') + i} title={r.jev_quote ? `Jev: “${r.jev_quote}”` : undefined}>
                      <td>
                        {inRun ? (
                          <a href="#" onClick={(e) => (e.preventDefault(), openAd(r.ad_id!))} className="serif">
                            {r.headline ?? r.ad_id}
                          </a>
                        ) : (
                          <span className="serif">{r.headline ?? r.ad_id}</span>
                        )}
                        {r.jev_quote && <div className="tiny faint" style={{ fontStyle: 'italic' }}>Jev: “{r.jev_quote}”</div>}
                      </td>
                      <td>
                        <span className="dot" style={{ background: islandColor(r.island ?? '') }} /> {r.island ?? '—'}
                      </td>
                      <td className="mono">{dot2(c)}</td>
                      <td className="mono">{j == null ? '—' : j.toFixed(1)}</td>
                      <td className="gap">
                        <b>{g == null ? '—' : g.toFixed(2)}</b>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
          {res.cypher && <pre className="cypher">{res.cypher}</pre>}
        </>
      )}
    </div>
  )
}

function PropValue({ v }: { v: unknown }) {
  if (v == null || v === '') return <span className="faint">—</span>
  if (typeof v === 'string') {
    if (/^https?:\/\//.test(v))
      return (
        <a href={v} target="_blank" rel="noreferrer noopener">
          {v}
        </a>
      )
    return <span>{v}</span>
  }
  if (typeof v === 'number') return <span className="mono">{Number.isInteger(v) ? v : v.toFixed(3)}</span>
  if (typeof v === 'boolean') return <span className="mono">{String(v)}</span>
  if (Array.isArray(v) && v.every((x) => typeof x !== 'object'))
    return (
      <span className="row wrap" style={{ gap: '0.25rem' }}>
        {v.length === 0 && <span className="faint">[]</span>}
        {v.map((x, i) => (
          <span key={i} className="gb-tag">
            <PropValue v={x} />
          </span>
        ))}
      </span>
    )
  return <pre className="mono gb-json">{JSON.stringify(v, null, 2)}</pre>
}

function NodePanel({
  node,
  onClose,
  inRun,
  onOpenAd,
  degree,
}: {
  node: GraphNode
  onClose: () => void
  inRun: boolean
  onOpenAd: () => void
  degree: number
}) {
  const c = nodeColor(node)
  const entries = Object.entries(node.props ?? {}).filter(([k]) => k !== 'text' || node.label !== node.props.text)
  return (
    <div className="gb-node panel" style={{ borderTop: `4px solid ${c}` }}>
      <div className="row" style={{ alignItems: 'flex-start' }}>
        <span className="caps" style={{ color: c }}>
          {node.type}
          {node.type === 'Lesson' && ` · ${node.props.polarity === 'fails' ? 'fails' : 'works'}`}
        </span>
        <span className="spacer" />
        <button className="sm ghost" onClick={onClose}>
          ✕
        </button>
      </div>
      <div className={node.type === 'Ad' ? 'species gb-node-label' : 'gb-node-label'}>{node.label || node.id}</div>
      <div className="tiny faint mono">
        {node.id} · {degree} edge{degree === 1 ? '' : 's'}
      </div>
      {node.type === 'Ad' && (
        <div className="row">
          <button className="sm primary" disabled={!inRun} onClick={onOpenAd} title={inRun ? '' : 'this ad belongs to another run'}>
            Open ad
          </button>
          {!inRun && <span className="tiny faint">from another run</span>}
        </div>
      )}
      <div className="gb-props">
        {entries.map(([k, v]) => (
          <div key={k} style={{ display: 'contents' }}>
            <div className="k">{k}</div>
            <div className="v">
              <PropValue v={v} />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
