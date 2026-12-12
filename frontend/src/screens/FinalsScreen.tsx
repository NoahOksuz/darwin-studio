import { useEffect, useRef, useState } from 'react'
import './finals.css'
import { QRCodeSVG } from 'qrcode.react'
import { api } from '../api'
import { useRun } from '../state/context'
import { dot2 } from '../components/dna'
import type { RunState } from '../state/reducer'
import { SOURCE_LABELS, crowdFitness, primaryFitness, primaryFitnessKind, type Ad } from '../types'
import { fitnessKeyValue } from '../components/jev'
import { fmtPct, islandColor } from '../theme'
import { WinnerModal, pickWinner } from './WinnerScreen'
import { AdVisual, SourceBadge } from '../components/bits'
import { useAction } from '../components/useAction'

/** Real brox score = ad.fitness.brox (latest import, non-simulated reactions only — same as the backend). */
function broxScore(state: RunState, ad: Ad): { score: number; n: number } | null {
  if (!('brox' in ad.fitness)) return null
  const real = (state.reactions[ad.id] ?? []).filter((r) => r.judge_kind === 'brox' && !r.simulated)
  const lastSeq = real.reduce((m, r) => Math.max(m, r.importSeq ?? -1), -1)
  const n = real.filter((r) => (r.importSeq ?? -1) === lastSeq).length
  return { score: ad.fitness.brox, n }
}

/** TEST FIXTURE / synthetic pastes: shown, clearly labelled, never counted as brox. */
function fixtureScore(state: RunState, ad: Ad): number | null {
  const rs = (state.reactions[ad.id] ?? []).filter((r) => r.judge_kind === 'brox' && r.simulated)
  if (!rs.length) return null
  const lastSeq = rs.reduce((m, r) => Math.max(m, r.importSeq ?? -1), -1)
  const last = rs.filter((r) => (r.importSeq ?? -1) === lastSeq)
  return last.reduce((a, r) => a + r.score, 0) / last.length
}

function argmax<T>(xs: T[], f: (x: T) => number | null): T | null {
  let best: T | null = null
  let bv = -Infinity
  for (const x of xs) {
    const v = f(x)
    if (v != null && v > bv) {
      bv = v
      best = x
    }
  }
  return best
}

export function FinalsScreen({ openWinner = false }: { openWinner?: boolean }) {
  const { state, readOnly, runId } = useRun()
  const act = useAction()
  const [exportText, setExportText] = useState<string | null>(null)
  const [importText, setImportText] = useState('')
  const [host, setHost] = useState(typeof window !== 'undefined' ? window.location.origin : 'http://localhost:5173')
  const [revealed, setRevealed] = useState(false)
  const [copied, setCopied] = useState(false)

  const f = state.finals
  const labelOf: Record<string, string> = {}
  for (const [l, id] of Object.entries(f.labels)) labelOf[id] = l
  const finalists = f.finalist_ids.map((id) => state.ads[id]).filter(Boolean)
  const totalVotes = Object.values(f.votes).reduce((a, b) => a + b, 0)
  const voteUrl = `${host.replace(/\/$/, '')}/vote`
  const shownExport = exportText ?? state.exportedText
  const votesOf = (a: Ad) => f.votes[labelOf[a.id]] ?? 0

  // podium order: the crowned winner, then room votes, then fitness
  const ranked = [...finalists].sort(
    (a, b) =>
      Number(b.id === state.winnerId) - Number(a.id === state.winnerId) || votesOf(b) - votesOf(a) || primaryFitness(b) - primaryFitness(a),
  )
  const { winner: leader, provisional } = pickWinner(state)
  const [modalId, setModalId] = useState<string | null>(() => (openWinner ? (leader?.id ?? null) : null))
  const modalAd = modalId ? state.ads[modalId] : undefined
  // old /winner links: open the pop-up once the streamed state knows the winner (or the run is finished)
  const autoOpened = useRef<string | null>(modalId)
  useEffect(() => {
    if (!openWinner || !leader) return
    if (!(state.winnerId || state.status === 'finished' || finalists.length)) return
    // first open, or the winner arrived after we showed the provisional leader (and the user hasn't moved on)
    if (autoOpened.current == null || (autoOpened.current !== leader.id && modalId === autoOpened.current)) {
      autoOpened.current = leader.id
      setModalId(leader.id)
    }
  }, [openWinner, leader, state.winnerId, state.status, finalists.length, modalId])

  const crowdFav = argmax(finalists, (a) => (primaryFitnessKind(a) ? primaryFitness(a) : null))
  const broxTop = argmax(finalists, (a) => broxScore(state, a)?.score ?? null)
  const roomTop = totalVotes ? argmax(finalists, (a) => votesOf(a)) : null

  // visual order: #2 left, #1 centre, #3 right
  const slots = [ranked[1], ranked[0], ranked[2]]
  const rankOf = [2, 1, 3]

  return (
    <div className="col" style={{ gap: '1rem' }}>
      <div className="row wrap">
        <div className="col" style={{ gap: '0.3rem' }}>
          <span className="mono-meta">Finals · {state.winnerId ? 'the winner is crowned' : 'simulated crowd vs the room'}</span>
          <h1 className="sentence">{state.winnerId ? 'The podium. Click an idea to see all of it.' : 'Three finalists. The room decides.'}</h1>
        </div>
        <span className="spacer" />
        {f.voting_open && <span className="pill ok">voting open</span>}
        {!readOnly && (
          <>
            <button
              className="primary"
              disabled={act.busy || finalists.length > 0}
              onClick={() => act.run(() => api.finals(runId), 'finals started — voting is open')}
            >
              Start finals
            </button>
            <button
              disabled={act.busy || finalists.length === 0 || state.status === 'finished'}
              onClick={() =>
                act.run(async () => {
                  await api.finish(runId)
                }, 'run finished — the winner is on the podium')
              }
            >
              Finish & crown winner
            </button>
          </>
        )}
      </div>
      {act.error && <div className="error">{act.error}</div>}
      {act.msg && <div className="notice">{act.msg}</div>}

      {finalists.length === 0 ? (
        <div className="empty">
          No finalists yet. Approve the last generation, then press “Start finals”.
          {leader && (
            <div style={{ marginTop: '0.8rem' }}>
              <button className="sm" onClick={() => setModalId(leader.id)}>
                See the current leader
              </button>
            </div>
          )}
        </div>
      ) : (
        <div className={'podium-wrap' + (f.voting_open ? ' with-vote' : '')}>
          <div className="podium">
            {slots.map((ad, i) => {
              const rank = rankOf[i]
              if (!ad) return <div key={'empty' + rank} className={`podium-col r${rank}`} />
              const isWin = rank === 1
              const crowned = ad.id === state.winnerId
              const kind = primaryFitnessKind(ad)
              const votes = votesOf(ad)
              const hasImg = ad.assets.some((a) => a.kind === 'image')
              return (
                <div key={ad.id} className={`podium-col r${rank}`}>
                  <button
                    className={'podium-card' + (isWin ? ' first' : '')}
                    onClick={() => setModalId(ad.id)}
                    aria-label={`#${rank} ${ad.headline} — open the full idea`}
                  >
                    {isWin && (
                      <span className="podium-crown">
                        <span aria-hidden="true">♛</span> {crowned ? 'Winner' : 'Leading'}
                      </span>
                    )}
                    {hasImg && (
                      <div className="podium-img">
                        <AdVisual ad={ad} brand={state.brief.brand} scale={0.5} />
                      </div>
                    )}
                    <span className="podium-chip mono-meta">
                      <span className="dot" style={{ background: islandColor(ad.island) }} />
                      {labelOf[ad.id] ? `${labelOf[ad.id]} · ` : ''}
                      {ad.island}
                    </span>
                    <span className="podium-headline">{ad.headline}</span>
                    <span className="podium-stats mono-meta">
                      <span>fitness {dot2(primaryFitness(ad))}</span>
                      <span title={`Simulated crowd (MiroFish or LLM panel)${kind ? ' · ' + SOURCE_LABELS[kind] : ''}`}>crowd {kind ? dot2(crowdFitness(ad)) : '—'}</span>
                      <span title="Jev score (out of 10)">Jev {ad.fitness.jev != null ? fitnessKeyValue('jev', ad.fitness.jev) : '—'}</span>
                      <span>
                        {votes} vote{votes === 1 ? '' : 's'}
                      </span>
                    </span>
                  </button>
                  <div className="podium-step">
                    <span>{rank}</span>
                  </div>
                </div>
              )
            })}
          </div>

          {f.voting_open && (
            <aside className="vote-mini">
              <div className="mono-meta">Vote now · {totalVotes} cast</div>
              <div style={{ background: '#fff', padding: 6, borderRadius: 8 }}>
                <QRCodeSVG value={voteUrl} size={120} />
              </div>
              <div className="mono tiny">{voteUrl}</div>
              <input value={host} onChange={(e) => setHost(e.target.value)} title="Type the LAN host (e.g. http://192.168.1.20:5173) so phones can reach it" />
              {/localhost|127\.0\.0\.1/.test(host) && <div className="tiny faint">Phones can’t reach localhost — type your LAN IP.</div>}
            </aside>
          )}
        </div>
      )}

      {finalists.length > 0 && (
        <details className="finals-more">
          <summary className="mono-meta">brox export / import · did the crowd's favourite survive?</summary>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem', marginTop: '0.8rem' }}>
            <div className="panel col">
              <h3>Export for brox</h3>
              <div className="small muted">
                Paste into Ask Brox (app.brox.ai) as a message test. Darwin Studio never calls brox; results come back by hand.
              </div>
              <div className="row">
                <button
                  disabled={act.busy || readOnly}
                  onClick={() =>
                    act.run(async () => {
                      const t = await api.exportFinals(runId, 'text')
                      setExportText(typeof t === 'string' ? t : JSON.stringify(t, null, 2))
                    })
                  }
                >
                  Export text
                </button>
                {!readOnly && (
                  <a className="btn" href={api.exportUrl(runId, 'csv')} download={`${runId}_finalists.csv`}>
                    Download CSV
                  </a>
                )}
                {shownExport && (
                  <button
                    className="sm"
                    onClick={() => {
                      navigator.clipboard?.writeText(shownExport).then(() => setCopied(true))
                      setTimeout(() => setCopied(false), 1500)
                    }}
                  >
                    {copied ? 'Copied' : 'Copy'}
                  </button>
                )}
              </div>
              {shownExport && <textarea readOnly rows={7} value={shownExport} className="mono" />}
            </div>
            <div className="panel col">
              <h3>Import brox results</h3>
              <div className="small muted">Paste the Ask Brox output (text or CSV). Only real imported results are shown — never simulated.</div>
              <textarea rows={6} value={importText} onChange={(e) => setImportText(e.target.value)} disabled={readOnly} placeholder="Paste brox results here…" />
              <div className="row">
                <button
                  className="primary"
                  disabled={readOnly || act.busy || !importText.trim()}
                  onClick={() => act.run(() => api.importFinals(runId, importText).then((r) => (setImportText(''), r)), 'brox results imported')}
                >
                  Import
                </button>
                {f.brox_imported ? <span className="pill ok">imported ({f.brox_source})</span> : <span className="faint serif" style={{ fontStyle: 'italic' }}>awaiting brox import</span>}
                {!f.brox_imported && finalists.some((a) => fixtureScore(state, a) != null) && (
                  <span className="pill">test fixture only — not real brox data</span>
                )}
              </div>
              {finalists.map((a) => {
                const bx = broxScore(state, a)
                const fx = fixtureScore(state, a)
                return bx || fx != null ? (
                  <div key={a.id} className="row tiny" style={{ justifyContent: 'space-between' }}>
                    <span>{labelOf[a.id]} · {a.species_name}</span>
                    {bx && <SourceBadge kind="brox" label={`${SOURCE_LABELS.brox} ${dot2(bx.score)}`} simulated={false} />}
                    {fx != null && <SourceBadge kind="brox_test" label={`${SOURCE_LABELS.brox_test} ${fmtPct(fx)}`} simulated />}
                  </div>
                ) : null
              })}
            </div>
          </div>
          <div className="col" style={{ alignItems: 'center', marginTop: '1rem' }}>
            {!revealed ? (
              <button className="primary" onClick={() => setRevealed(true)}>
                Reveal: did the crowd's favourite survive real people?
              </button>
            ) : (
              <div className="reveal" style={{ width: '100%' }}>
                <div className="caps muted">Simulated favourite</div>
                <h2 className="serif">{crowdFav ? `${labelOf[crowdFav.id]} · ${crowdFav.species_name}` : '—'}</h2>
                <div className="row" style={{ justifyContent: 'center', gap: '3rem', margin: '1rem 0' }}>
                  <div>
                    <div className="caps muted">brox twins picked</div>
                    <div className="big-label" style={{ fontSize: '2.2rem' }}>{broxTop ? labelOf[broxTop.id] : 'awaiting import'}</div>
                  </div>
                  <div>
                    <div className="caps muted">the room picked</div>
                    <div className="big-label" style={{ fontSize: '2.2rem' }}>{roomTop ? labelOf[roomTop.id] : 'no votes yet'}</div>
                  </div>
                </div>
                <h2>
                  {(() => {
                    const real = broxTop ?? roomTop
                    if (!crowdFav || !real) return 'Not enough real-people data yet.'
                    const who = broxTop ? 'Real-person twins' : 'The room'
                    return real.id === crowdFav.id
                      ? `It survived. ${who} agreed with the simulation.`
                      : `Extinct! ${who} preferred ${labelOf[real.id]} — ${real.species_name}.`
                  })()}
                </h2>
                <button className="sm" onClick={() => setRevealed(false)}>
                  hide
                </button>
              </div>
            )}
          </div>
        </details>
      )}

      {modalAd && (
        <WinnerModal
          ad={modalAd}
          provisional={modalAd.id === state.winnerId ? false : modalAd.id === leader?.id ? provisional : true}
          label={
            modalAd.id === state.winnerId || (modalAd.id === leader?.id && !state.winnerId)
              ? undefined
              : `Finalist #${ranked.findIndex((a) => a.id === modalAd.id) + 1}`
          }
          onClose={() => setModalId(null)}
        />
      )}
    </div>
  )
}
