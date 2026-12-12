import { useEffect } from 'react'
import { useRun } from '../state/context'
import { lineagePath, opinionsCount, type RunState } from '../state/reducer'
import { GENE_KEYS, primaryFitness, type Ad } from '../types'
import { GENE_LABEL, fmtUsd, islandColor } from '../theme'
import { HelixLink } from '../components/dna'
import { AdVisual, LessonCard } from '../components/bits'
import { JevVerdictPanel } from '../components/jev'
import { WinnerVideo, adVideo } from '../components/WinnerVideo'
import { FinalsScreen } from './FinalsScreen'

/** The winner (run_finished), else the provisional leader among finalists / living ads. */
export function pickWinner(state: RunState): { winner?: Ad; provisional: boolean } {
  const w = state.winnerId ? state.ads[state.winnerId] : undefined
  if (w) return { winner: w, provisional: false }
  const pool = (state.finals.finalist_ids.length ? state.finals.finalist_ids.map((id) => state.ads[id]) : Object.values(state.ads)).filter(
    (a) => a && (a.status === 'alive' || a.status === 'rescued'),
  )
  return { winner: pool.sort((a, b) => primaryFitness(b) - primaryFitness(a))[0], provisional: true }
}

/** Old /winner links: the Finals podium with the winner pop-up open. */
export function WinnerScreen() {
  return <FinalsScreen openWinner />
}

/** Pop-up with the entire idea: 20 s video, headline, script, genome, lineage, lessons. */
export function WinnerModal({ ad, provisional, label, onClose }: { ad: Ad; provisional: boolean; label?: string; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <button className="close ghost" onClick={onClose}>
          Close ✕
        </button>
        <WinnerDetail winner={ad} provisional={provisional} label={label} />
      </div>
    </div>
  )
}

function WinnerDetail({ winner, provisional, label }: { winner: Ad; provisional: boolean; label?: string }) {
  const { state, openAd } = useRun()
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
    <div className="col" style={{ gap: '2rem' }}>
    {(!label || adVideo(winner)) && <WinnerVideo ad={winner} provisional={provisional} />}
    <div className="winner">
      <AdVisual ad={winner} brand={state.brief.brand} scale={1.4} />
      <div className="col" style={{ gap: '1.1rem' }}>
        <div className="mono-meta row" style={{ gap: '0.45rem' }}>
          <span className="dot" style={{ background: c }} />
          {label ?? (provisional ? 'Current leader (provisional — run not finished)' : 'The winning genome')} · {winner.species_name} · {winner.island} · gen {winner.generation}
        </div>
        <h1 className="sentence" style={{ fontSize: 'clamp(36px, 3.4vw, 56px)' }}>{winner.headline}</h1>
        <div className="muted" style={{ fontSize: '1.1rem' }}>
          {winner.script}
        </div>
        <div className="panels">
          <JevVerdictPanel
            ad={winner}
            extra={
              <span>
                <b>{path.length}</b>
                generations on the line
              </span>
            }
          />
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
