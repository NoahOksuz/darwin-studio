import { useRun } from '../state/context'
import { lineagePath, opinionsCount } from '../state/reducer'
import { GENE_KEYS, SOURCE_LABELS, primaryFitness, type Ad } from '../types'
import { GENE_LABEL, fmtPct, fmtUsd, islandColor } from '../theme'
import { AdVisual, SourceBadge } from '../components/bits'

export function WinnerScreen() {
  const { state, openAd } = useRun()
  let winner: Ad | undefined = state.winnerId ? state.ads[state.winnerId] : undefined
  let provisional = false
  if (!winner) {
    const pool = (state.finals.finalist_ids.length ? state.finals.finalist_ids.map((id) => state.ads[id]) : Object.values(state.ads)).filter(
      (a) => a && (a.status === 'alive' || a.status === 'rescued'),
    )
    winner = pool.sort((a, b) => primaryFitness(b) - primaryFitness(a))[0]
    provisional = true
  }
  if (!winner) return <div className="empty">No winner yet — evolution takes time.</div>

  const c = islandColor(winner.island)
  const path = lineagePath(state, winner.id).reverse()
  const st = state.finishStats ?? {}
  const minutes = st.minutes ?? (state.lastTs - state.firstTs) / 60
  const stats: [string, string][] = [
    ['ads bred', String(st.ads_bred ?? Object.keys(state.ads).length)],
    ['opinions collected', String(st.opinions ?? opinionsCount(state))],
    ['generations', String(st.generations ?? state.generations.length)],
    ['minutes', minutes.toFixed(1)],
    ['cost', fmtUsd(st.cost_usd ?? state.cost_usd_total)],
  ]

  return (
    <div className="winner">
      <AdVisual ad={winner} brand={state.brief.brand} scale={1.4} />
      <div className="col" style={{ gap: '1.1rem' }}>
        <div className="caps" style={{ color: c }}>
          {provisional ? 'Current leader (provisional — run not finished)' : 'The winning genome'} · {winner.island} · gen {winner.generation}
        </div>
        <h1 className="species" style={{ color: c }}>
          {winner.species_name}
        </h1>
        <div style={{ fontSize: '1.8rem', fontWeight: 700, lineHeight: 1.2 }}>{winner.headline}</div>
        <div className="muted" style={{ fontSize: '1.15rem' }}>
          {winner.script}
        </div>
        <div className="genome-table" style={{ fontSize: '1.05rem' }}>
          {GENE_KEYS.map((k) => (
            <div key={k} style={{ display: 'contents' }}>
              <div className="k">{GENE_LABEL[k]}</div>
              <div>{winner.genome[k]}</div>
            </div>
          ))}
        </div>
        <div className="row wrap">
          {Object.entries(winner.fitness).map(([k, v]) => (
            <span key={k} className="pill">
              <SourceBadge kind={k} label={SOURCE_LABELS[k] ?? k} /> <b>{fmtPct(v)}</b>
            </span>
          ))}
        </div>
        <div>
          <div className="caps muted" style={{ marginBottom: '0.4rem' }}>
            Lineage back to generation 0
          </div>
          <div className="lineage-path">
            {path.map((a, i) => (
              <span key={a.id} className="row" style={{ gap: '0.5rem' }}>
                <span className="step" onClick={() => openAd(a.id)} style={{ borderColor: islandColor(a.island) }}>
                  <span className="tiny faint">g{a.generation} · {a.origin}</span>
                  <br />
                  <span className="species">{a.species_name}</span>
                </span>
                {i < path.length - 1 && <span className="faint">→</span>}
              </span>
            ))}
          </div>
        </div>
        <div className="row wrap" style={{ gap: '2.5rem', marginTop: '0.5rem' }}>
          {stats.map(([l, n]) => (
            <div className="stat" key={l}>
              <span className="n">{n}</span>
              <span className="l">{l}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
