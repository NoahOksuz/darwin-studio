import { useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useRun } from '../state/context'
import { CrowdHelix, dot2 } from '../components/dna'
import { crowdBuckets } from './TreeScreen'
import type { RunState } from '../state/reducer'
import { SOURCE_LABELS, crowdFitness, primaryFitness, primaryFitnessKind, type Ad } from '../types'
import { fmtPct, islandColor } from '../theme'
import { AdVisual, SourceBadge } from '../components/bits'
import { useAction } from '../components/useAction'
import { JevVerdictPanel } from '../components/jev'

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

export function FinalsScreen() {
  const { state, readOnly, runId, openAd, basePath } = useRun()
  const navigate = useNavigate()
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

  const crowdFav = argmax(finalists, (a) => (primaryFitnessKind(a) ? primaryFitness(a) : null))
  const broxTop = argmax(finalists, (a) => broxScore(state, a)?.score ?? null)
  const roomTop = totalVotes ? argmax(finalists, (a) => f.votes[labelOf[a.id]] ?? 0) : null

  return (
    <div className="col" style={{ gap: '1rem' }}>
      <div className="row wrap">
        <div className="col" style={{ gap: '0.3rem' }}>
          <span className="mono-meta">Finals · simulated crowd vs brox twins vs the room</span>
          <h1 className="sentence">Did the simulated crowd's favourite survive real people?</h1>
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
                  navigate(`${basePath}/winner`)
                }, 'run finished')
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
        <div className="empty">Finals have not started. Approve the last generation, then press “Start finals”.</div>
      ) : (
        <div className="finals-grid">
          {finalists.map((ad) => {
            const label = labelOf[ad.id] ?? '?'
            const kind = primaryFitnessKind(ad)
            const bx = broxScore(state, ad)
            const fx = fixtureScore(state, ad)
            const votes = f.votes[label] ?? 0
            const c = islandColor(ad.island)
            return (
              <div key={ad.id} className={'panel col finalist-card' + (ad.id === state.winnerId ? ' won' : '')} style={{ gap: '0.8rem' }}>
                <div className="row" style={{ alignItems: 'flex-start' }}>
                  <span className="big-label">{label}</span>
                  <div className="grow">
                    <div className="mono-meta row" style={{ gap: '0.4rem', cursor: 'pointer' }} onClick={() => openAd(ad.id)}>
                      <span className="dot" style={{ background: c }} />
                      {ad.species_name}
                    </div>
                    <div className="tiny faint">
                      {ad.island} · gen {ad.generation}
                    </div>
                  </div>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '150px 1fr', gap: '0.8rem' }}>
                  <AdVisual ad={ad} brand={state.brief.brand} scale={0.45} />
                  <div>
                    <div className="serif" style={{ fontSize: '1.45rem', lineHeight: 1.1, letterSpacing: '-0.01em' }}>{ad.headline}</div>
                    <div className="small muted" style={{ marginTop: '0.3rem' }}>
                      {ad.script}
                    </div>
                  </div>
                </div>

                <div className="score-col">
                  <h4>Simulated crowd (MiroFish or LLM panel)</h4>
                  <div className="row" style={{ justifyContent: 'space-between' }}>
                    <SourceBadge kind={kind} label={kind ? SOURCE_LABELS[kind] : 'not judged'} simulated />
                    <b className="score-n">{kind ? dot2(crowdFitness(ad)) : '—'}</b>
                  </div>
                  {(() => {
                    const cb = crowdBuckets(state, ad.id)
                    return cb.buckets.some((b) => b.n) ? (
                      <>
                        <CrowdHelix buckets={cb.buckets} height={60} />
                        <div className="legend" style={{ fontSize: 12 }}>
                          {cb.buckets.map((b) => (
                            <span key={b.label}>
                              <i style={{ background: b.tone === 'amber' ? 'var(--amber)' : b.tone === 'violet' ? 'var(--violet)' : 'var(--grey)' }} />
                              {b.n} {b.label}
                            </span>
                          ))}
                        </div>
                      </>
                    ) : null
                  })()}
                </div>
                <JevVerdictPanel ad={ad} compact />
                <div className="score-col">
                  <h4>brox twins (real-person twins)</h4>
                  {bx ? (
                    <div className="row" style={{ justifyContent: 'space-between' }}>
                      <SourceBadge kind="brox" label={f.brox_source === 'manual' ? SOURCE_LABELS.brox_manual : SOURCE_LABELS.brox} simulated={false} />
                      <b className="score-n">{dot2(bx.score)}</b>
                    </div>
                  ) : (
                    <div className="faint serif" style={{ fontStyle: 'italic' }}>
                      awaiting brox import
                    </div>
                  )}
                  {bx && bx.n > 0 && <div className="tiny faint">{bx.n} twin reactions in the latest import</div>}
                  {fx != null && (
                    <div className="row" style={{ justifyContent: 'space-between', marginTop: '0.3rem' }}>
                      <SourceBadge kind="brox_test" label={SOURCE_LABELS.brox_test} simulated />
                      <span className="faint">{fmtPct(fx)}</span>
                    </div>
                  )}
                </div>
                <div className="score-col">
                  <h4>Room vote (live)</h4>
                  <div className="vbar">
                    <div style={{ width: `${totalVotes ? (votes / totalVotes) * 100 : 0}%`, background: c }} />
                    <span>
                      {votes} vote{votes === 1 ? '' : 's'}
                      {totalVotes ? ` · ${Math.round((votes / totalVotes) * 100)}%` : ''}
                    </span>
                  </div>
                  <div className="tiny" style={{ marginTop: '0.2rem' }}>
                    <SourceBadge kind="room_vote" simulated={false} />
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {finalists.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 340px', gap: '1rem' }}>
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
              {f.brox_imported && <span className="pill ok">imported ({f.brox_source})</span>}
              {!f.brox_imported && finalists.some((a) => fixtureScore(state, a) != null) && (
                <span className="pill">test fixture only — not real brox data</span>
              )}
            </div>
          </div>
          <div className="panel col" style={{ alignItems: 'center' }}>
            <h3>Vote now</h3>
            <div style={{ background: '#fff', padding: 10, borderRadius: 10 }}>
              <QRCodeSVG value={voteUrl} size={200} />
            </div>
            <div className="mono small">{voteUrl}</div>
            <input value={host} onChange={(e) => setHost(e.target.value)} title="Type the LAN host (e.g. http://192.168.1.20:5173) so phones can reach it" />
            {/localhost|127\.0\.0\.1/.test(host) && <div className="tiny faint">Phones can’t reach localhost — type your LAN IP above.</div>}
            <div className="small">{totalVotes} votes cast</div>
          </div>
        </div>
      )}

      {finalists.length > 0 && (
        <div className="col" style={{ alignItems: 'center' }}>
          {!revealed ? (
            <button className="primary big" onClick={() => setRevealed(true)}>
              Reveal: did the crowd's favourite survive real people?
            </button>
          ) : (
            <div className="reveal" style={{ width: '100%' }}>
              <div className="caps muted">{finalists.some((a) => 'ensemble' in a.fitness) ? 'Simulated favourite (ensemble: crowd + Jev)' : "Simulated crowd's favourite"}</div>
              <h2 className="serif">
                {crowdFav ? `${labelOf[crowdFav.id]} · ${crowdFav.species_name}` : '—'}
              </h2>
              <div className="row" style={{ justifyContent: 'center', gap: '3rem', margin: '1rem 0' }}>
                <div>
                  <div className="caps muted">brox twins picked</div>
                  <div className="big-label" style={{ fontSize: '2.2rem' }}>
                    {broxTop ? labelOf[broxTop.id] : 'awaiting import'}
                  </div>
                </div>
                <div>
                  <div className="caps muted">the room picked</div>
                  <div className="big-label" style={{ fontSize: '2.2rem' }}>
                    {roomTop ? labelOf[roomTop.id] : 'no votes yet'}
                  </div>
                </div>
              </div>
              <h2>
                {(() => {
                  const real = broxTop ?? roomTop
                  if (!crowdFav || !real) return 'Not enough real-people data yet.'
                  const who = broxTop ? 'real-person twins' : 'the room'
                  return real.id === crowdFav.id
                    ? `It survived. ${who === 'the room' ? 'The room' : 'Real-person twins'} agreed with the simulation.`
                    : `Extinct! ${who === 'the room' ? 'The room' : 'Real-person twins'} preferred ${labelOf[real.id]} — ${real.species_name}.`
                })()}
              </h2>
              <button className="sm" onClick={() => setRevealed(false)}>
                hide
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
