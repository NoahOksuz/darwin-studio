import { useRun } from '../state/context'
import { lineagePath, opinionsCount } from '../state/reducer'
import { GENE_KEYS, SOURCE_LABELS, primaryFitness, primaryFitnessKind, type Ad } from '../types'
import { GENE_LABEL, fmtUsd, islandColor } from '../theme'
import { HelixLink, dot2 } from '../components/dna'
import { AdVisual, LessonCard, SourceBadge } from '../components/bits'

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
  const quote = [...(state.reactions[winner.id] ?? [])].filter((r) => r.quote).sort((a, b) => b.score - a.score)[0]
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
        <div className="mono-meta row" style={{ gap: '0.45rem' }}>
          <span className="dot" style={{ background: c }} />
          {provisional ? 'Current leader (provisional — run not finished)' : 'The winning genome'} · {winner.species_name} · {winner.island} · gen {winner.generation}
        </div>
        <h1 className="sentence" style={{ fontSize: 'clamp(36px, 3.4vw, 56px)' }}>{winner.headline}</h1>
        <div className="muted" style={{ fontSize: '1.1rem' }}>
          {winner.script}
        </div>
        <div className="panels">
          <div className="card-p">
            <h4>The judge's verdict</h4>
            {quote?.quote && <p className="verdict-q">“{quote.quote}”</p>}
            <div className="nums">
              {Object.entries(winner.fitness).map(([k, v]) => (
                <span key={k}>
                  <b>{dot2(v)}</b>
                  {(SOURCE_LABELS[k] ?? k).split(' (')[0].toLowerCase()}
                </span>
              ))}
              <span>
                <b>{path.length}</b>
                generations on the line
              </span>
            </div>
            {quote ? <SourceBadge kind={quote.judge_kind} label={quote.judge} /> : primaryFitnessKind(winner) && <SourceBadge kind={primaryFitnessKind(winner)} />}
          </div>
          <div className="card-p">
            <h4>Take it home</h4>
            <div className="ad-soft">
              <b>{winner.headline}</b>
              <span>
                {winner.species_name} · {winner.assets.length ? 'rendered visual' : 'text genome'}
              </span>
            </div>
            <div className="btn-row">
              <button className="primary" onClick={() => openAd(winner.id)}>
                Open the ad
              </button>
              <button onClick={() => exportWinner(winner, state.id)}>Export</button>
            </div>
          </div>
        </div>
        <div className="genome-table" style={{ fontSize: '1.05rem' }}>
          {GENE_KEYS.map((k) => (
            <div key={k} style={{ display: 'contents' }}>
              <div className="k">{GENE_LABEL[k]}</div>
              <div>{winner.genome[k]}</div>
            </div>
          ))}
        </div>
        <div>
          <div className="caps muted" style={{ marginBottom: '0.4rem' }}>
            Lineage back to generation 0
          </div>
          <div className="lineage-path">
            {path.map((a, i) => (
              <span key={a.id} className="row" style={{ gap: '0.5rem' }}>
                <span className={'step' + (a.id === winner.id ? ' last' : '')} onClick={() => openAd(a.id)}>
                  <span className="mono-meta">g{a.generation} · {a.origin}</span> {a.species_name}
                </span>
                {i < path.length - 1 && (
                  <svg width="56" height="20" aria-hidden="true">
                    <HelixLink from={[0, 10]} to={[56, 10]} kind="survivor" amp={5} />
                  </svg>
                )}
              </span>
            ))}
          </div>
        </div>
        {state.lessons.length > 0 && (
          <div className="col" style={{ gap: '0.5rem' }}>
            <div className="row wrap" style={{ alignItems: 'baseline' }}>
              <h3>🧬 What this run taught the studio</h3>
              <span className="tiny muted">
                {state.lessons.length} lesson{state.lessons.length === 1 ? '' : 's'} committed to the gene bank — the next idea starts from here ·{' '}
                <span className="sim-tag">SIM</span> simulated-crowd evidence
              </span>
            </div>
            <div className="lessons-grid">
              {state.lessons.map((l) => (
                <LessonCard key={l.id} lesson={l} compact />
              ))}
            </div>
          </div>
        )}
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

/** Client-side export of the winning genome + scores (no backend call). */
function exportWinner(ad: Ad, runId: string) {
  const blob = new Blob([JSON.stringify({ run_id: runId, ad }, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${runId}_winner.json`
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
