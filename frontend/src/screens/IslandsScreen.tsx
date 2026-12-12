import { useState } from 'react'
import { api, type GenebankDiff, type GenebankQueryResult } from '../api'
import { useRun } from '../state/context'
import { islandsOf, type RunState } from '../state/reducer'
import { GENE_KEYS, primaryFitness, type Ad } from '../types'
import { GENE_LABEL, ISLAND_SUBTITLE, islandColor } from '../theme'
import { useAction } from '../components/useAction'
import { IslandMap, type Migration } from '../components/IslandMap'

function dominant(state: RunState, island: string) {
  const all = Object.values(state.ads).filter((a) => a.island === island)
  const living = all.filter((a) => a.status === 'alive' || a.status === 'rescued')
  const latest = living.length ? Math.max(...living.map((a) => a.generation)) : -1
  const pool: Ad[] = living.filter((a) => a.generation === latest)
  const out: Record<string, { value: string; share: number; n: number }> = {}
  for (const k of GENE_KEYS) {
    const w: Record<string, number> = {}
    let tot = 0
    for (const a of pool) {
      const f = 0.2 + primaryFitness(a)
      w[a.genome[k]] = (w[a.genome[k]] ?? 0) + f
      tot += f
    }
    const top = Object.entries(w).sort((a, b) => b[1] - a[1])[0]
    if (top) out[k] = { value: top[0], share: top[1] / tot, n: pool.filter((a) => a.genome[k] === top[0]).length }
  }
  return { out, pool, latest }
}

function Cell({ v }: { v: unknown }) {
  if (v == null) return <span className="faint">—</span>
  if (typeof v === 'object') return <span className="mono">{JSON.stringify(v)}</span>
  return <>{String(v)}</>
}

function RowsTable({ rows }: { rows: Record<string, unknown>[] }) {
  if (!rows.length) return <div className="faint small">0 rows</div>
  const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r))))
  return (
    <table className="rows">
      <thead>
        <tr>
          {cols.map((c) => (
            <th key={c}>{c}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.slice(0, 30).map((r, i) => (
          <tr key={i}>
            {cols.map((c) => (
              <td key={c}>
                <Cell v={r[c]} />
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function IslandsScreen() {
  const { state, runId, mode, readOnly } = useRun()
  const islands = islandsOf(state)
  const [a, setA] = useState(islands[0] ?? 'UK')
  const [b, setB] = useState(islands[1] ?? 'Japan')
  const [diff, setDiff] = useState<(GenebankDiff & { clientMs: number }) | null>(null)
  const [big, setBig] = useState<(GenebankQueryResult & { clientMs: number }) | null>(null)
  const diffAct = useAction()
  const bigAct = useAction()
  const insAct = useAction()
  const [ins, setIns] = useState<(GenebankQueryResult & { clientMs: number }) | null>(null)
  const recordedInsights = [...state.genebankQueries].reverse().find((q) => q.name === 'winning_insights')
  const lastStreamQuery = [...state.genebankQueries].reverse().find((q) => q.name !== 'winning_insights')
  const [sel, setSel] = useState<string | null>(null)

  const allAds = Object.values(state.ads)
  const pins = islands.map((isl) => {
    const mine = allAds.filter((x) => x.island === isl)
    const scored = mine.filter((x) => Object.keys(x.fitness).length > 0)
    return { island: isl, count: mine.length, best: scored.length ? Math.max(...scored.map(primaryFitness)) : null }
  })
  const migSet = new Map<string, Migration>()
  for (const ad of allAds) {
    if (ad.origin !== 'migrant') continue
    for (const pid of ad.parents) {
      const from = state.ads[pid]?.island
      if (from && from !== ad.island) migSet.set(`${from}>${ad.island}`, { from, to: ad.island })
    }
  }
  const migrations = [...migSet.values()]

  if (!sel || !islands.includes(sel)) {
    return (
      <div className="col" style={{ gap: '1rem' }}>
        <div className="col" style={{ gap: '0.3rem' }}>
          <span className="mono-meta">Islands · {islands.join(' / ')}</span>
          <h1 className="sentence">Same brief, {islands.length === 3 ? 'three' : islands.length} cultures, divergent species.</h1>
          <span className="small muted">Click an island to see its species, research profile and the gene bank.</span>
        </div>
        <IslandMap pins={pins} migrations={migrations} onSelect={setSel} />
      </div>
    )
  }

  const selAds = allAds.filter((x) => x.island === sel)
  const bestAd = selAds.filter((x) => Object.keys(x.fitness).length > 0).sort((p, q) => primaryFitness(q) - primaryFitness(p))[0]
  const living = selAds.filter((x) => x.status === 'alive' || x.status === 'rescued').length
  const inMig = migrations.filter((m) => m.to === sel).map((m) => m.from)
  const outMig = migrations.filter((m) => m.from === sel).map((m) => m.to)

  return (
    <div className="col" style={{ gap: '1rem' }}>
      <div className="col" style={{ gap: '0.3rem' }}>
        <div className="row">
          <button onClick={() => setSel(null)}>← World</button>
          <span className="mono-meta">Islands · {sel}</span>
        </div>
      </div>
      <div className="islands-grid" style={{ gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)' }}>
        <div className="panel col" style={{ ['--ic' as string]: islandColor(sel), gap: '0.5rem' }}>
          <h3>Population</h3>
          <div className="small">
            {selAds.length} ads bred · {living} living
          </div>
          {bestAd && (
            <div className="profile-card" style={{ borderColor: islandColor(sel) + '88' }}>
              <div className="caps" style={{ color: islandColor(sel) }}>
                Best ad · fitness {primaryFitness(bestAd).toFixed(2)} · gen {bestAd.generation}
              </div>
              <div style={{ fontSize: '1.05rem' }}>{bestAd.headline}</div>
              <div className="tiny muted">{bestAd.species_name}</div>
            </div>
          )}
          {(inMig.length > 0 || outMig.length > 0) && (
            <div className="small">
              <span className="caps faint">Migrations</span>{' '}
              {inMig.length > 0 && <>arrived from {inMig.join(', ')}</>}
              {inMig.length > 0 && outMig.length > 0 && ' · '}
              {outMig.length > 0 && <>sent to {outMig.join(', ')}</>}
            </div>
          )}
        </div>
        {[sel].map((isl) => {
          const { out, pool, latest } = dominant(state, isl)
          const c = islandColor(isl)
          return (
            <div key={isl} className="panel" style={{ ['--ic' as string]: c }}>
              <div className="row" style={{ alignItems: 'baseline' }}>
                <h2 className="isl-title">{isl}</h2>
                <span className="faint small serif" style={{ fontStyle: 'italic' }}>
                  {ISLAND_SUBTITLE[isl]}
                </span>
              </div>
              {state.research?.islands?.[isl] && (
                <div className="profile-card" style={{ borderColor: c + '88', marginBottom: '0.6rem' }}>
                  <div className="caps" style={{ color: c }}>
                    Researched audience
                  </div>
                  <div className="small">{state.research.islands[isl].audience_notes}</div>
                  {state.research.islands[isl].seasonal_context && (
                    <div className="small" style={{ marginTop: '0.3rem' }}>
                      <span className="caps" style={{ color: 'var(--ok)' }}>
                        Season
                      </span>{' '}
                      {state.research.islands[isl].seasonal_context}
                    </div>
                  )}
                  {state.research.islands[isl].persona_hints?.length > 0 && (
                    <div className="tiny muted" style={{ marginTop: '0.3rem' }}>
                      Personas: {state.research.islands[isl].persona_hints.join(' · ')}
                    </div>
                  )}
                </div>
              )}
              <div className="tiny muted" style={{ marginBottom: '0.4rem' }}>
                Dominant genes among {pool.length} living ads{latest >= 0 ? ` of gen ${latest}` : ''} (fitness-weighted)
              </div>
              {GENE_KEYS.map((k) => (
                <div className="gene-row" key={k}>
                  <span className="caps faint">{GENE_LABEL[k]}</span>
                  <div>
                    <div style={{ fontSize: '0.95rem' }}>{out[k]?.value ?? <span className="faint">—</span>}</div>
                    {out[k] && <div className="share" style={{ width: `${Math.round(out[k].share * 100)}%`, background: c }} />}
                  </div>
                </div>
              ))}
            </div>
          )
        })}
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
        <div className="panel col">
          <div className="row">
            <h3>Diff species from the gene bank</h3>
          </div>
          <div className="row">
            <select value={a} onChange={(e) => setA(e.target.value)} style={{ width: '9rem' }}>
              {islands.map((i) => (
                <option key={i}>{i}</option>
              ))}
            </select>
            <span className="muted">vs</span>
            <select value={b} onChange={(e) => setB(e.target.value)} style={{ width: '9rem' }}>
              {islands.map((i) => (
                <option key={i}>{i}</option>
              ))}
            </select>
            <button
              className="primary"
              disabled={diffAct.busy || mode === 'fixture'}
              onClick={() =>
                diffAct.run(async () => {
                  const t0 = performance.now()
                  const r = await api.diff(runId, a, b)
                  setDiff({ ...r, clientMs: performance.now() - t0 })
                })
              }
            >
              Diff species
            </button>
          </div>
          {diffAct.error && <div className="error">{diffAct.error}</div>}
          {diff && (
            <>
              <div className="small muted">
                {diff.a} vs {diff.b} · {diff.ms != null ? `${diff.ms.toFixed(1)} ms in bank · ` : ''}
                {diff.clientMs.toFixed(0)} ms round-trip
              </div>
              <table className="rows">
                <thead>
                  <tr>
                    <th>gene</th>
                    <th style={{ color: islandColor(diff.a) }}>{diff.a} top</th>
                    <th style={{ color: islandColor(diff.b) }}>{diff.b} top</th>
                    <th>split?</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(diff.genes ?? {}).map(([k, g]) => (
                    <tr key={k}>
                      <td className="caps faint">{GENE_LABEL[k] ?? k}</td>
                      <td>
                        <Cell v={Array.isArray(g.a_top) ? g.a_top.map((x) => (typeof x === 'object' && x && 'value' in x ? (x as { value: string }).value : x)).join(', ') : g.a_top} />
                      </td>
                      <td>
                        <Cell v={Array.isArray(g.b_top) ? g.b_top.map((x) => (typeof x === 'object' && x && 'value' in x ? (x as { value: string }).value : x)).join(', ') : g.b_top} />
                      </td>
                      <td>{g.split ? <b style={{ color: 'var(--gold)' }}>SPLIT</b> : <span className="faint">shared</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <pre className="cypher">{diff.cypher}</pre>
            </>
          )}
        </div>

        <div className="panel col">
          <div className="row">
            <h3>Big query</h3>
            <span className="small muted">hooks that win in Japan but never survived in the UK</span>
          </div>
          <div className="row">
            <button
              className="primary"
              disabled={bigAct.busy || readOnly}
              onClick={() =>
                bigAct.run(async () => {
                  const t0 = performance.now()
                  const r = await api.query('hooks_japan_not_uk', undefined, runId)
                  setBig({ ...r, clientMs: performance.now() - t0 })
                })
              }
            >
              Run hooks_japan_not_uk
            </button>
            {readOnly && <span className="tiny faint">(recorded run: showing the recorded query below)</span>}
          </div>
          {bigAct.error && <div className="error">{bigAct.error}</div>}
          {(big ?? lastStreamQuery) && (
            <>
              <div className="row small">
                <span className="pill ok">{(big?.backend ?? lastStreamQuery?.backend) || 'gene bank'}</span>
                <span className="muted">
                  {(big?.ms ?? lastStreamQuery?.ms ?? 0).toFixed(1)} ms in bank
                  {big ? ` · ${big.clientMs.toFixed(0)} ms round-trip` : ' · recorded in event log'}
                </span>
              </div>
              <RowsTable rows={big?.rows ?? lastStreamQuery?.rows ?? []} />
              <pre className="cypher">{big?.cypher ?? lastStreamQuery?.cypher}</pre>
            </>
          )}
        </div>
      </div>

      <div className="panel col">
        <div className="row">
          <h3>Winning insights (gene bank)</h3>
          <span className="small muted">research findings that inspired surviving ads — across every run in TuringDB</span>
        </div>
        <div className="row">
          <button
            className="primary"
            disabled={insAct.busy || readOnly}
            onClick={() =>
              insAct.run(async () => {
                const t0 = performance.now()
                const r = await api.query('winning_insights', undefined, runId)
                setIns({ ...r, clientMs: performance.now() - t0 })
              })
            }
          >
            Winning insights (gene bank)
          </button>
          {readOnly && <span className="tiny faint">(recorded run: showing the recorded query, if any)</span>}
        </div>
        {insAct.error && <div className="error">{insAct.error}</div>}
        {(ins ?? recordedInsights) && (
          <>
            <div className="row small">
              <span className="pill ok">{(ins?.backend ?? recordedInsights?.backend) || 'gene bank'}</span>
              <span className="muted">
                {(ins?.ms ?? recordedInsights?.ms ?? 0).toFixed(1)} ms in bank
                {ins ? ` · ${ins.clientMs.toFixed(0)} ms round-trip` : ' · recorded in event log'}
              </span>
            </div>
            <RowsTable rows={ins?.rows ?? recordedInsights?.rows ?? []} />
            <pre className="cypher">{ins?.cypher ?? recordedInsights?.cypher}</pre>
          </>
        )}
      </div>
    </div>
  )
}
