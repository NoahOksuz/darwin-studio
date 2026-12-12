// CONTRACT §10 / §11 UI pieces: Jev (independent judge agent) and the crowd's twin votes.
import type { Ad } from '../types'
import { SOURCE_LABELS, crowdFitness, jevScore10, primaryFitness } from '../types'
import type { RunState } from '../state/reducer'
import { useRun } from '../state/context'
import { dot2 } from './dna'
import { SourceBadge } from './bits'
import { fmtUsd } from '../theme'

export const ENSEMBLE_LABEL = 'Ensemble (crowd + Jev)'

/** Label for a fitness key in a score list (ensemble is not a judge of its own). */
export const fitnessKeyLabel = (k: string) => (k === 'ensemble' ? ENSEMBLE_LABEL : SOURCE_LABELS[k] ?? k)
/** Value for a fitness key: Jev on its own 0–10 scale, everything else as ".81". */
export const fitnessKeyValue = (k: string, v: number) => (k === 'jev' ? (Math.round(v * 100) / 10).toFixed(1) : dot2(v))

export const jevW = (s: RunState) => s.settings.jev_weight ?? 0.5
export function weightCaption(w: number): string {
  if (Math.abs(w - 0.5) < 1e-6) return 'Today: equal weights'
  if (w <= 1e-6) return 'Crowd only — Jev is ignored'
  if (w >= 1 - 1e-6) return 'Jev only — the crowd is ignored'
  return `${Math.round((1 - w) * 100)}% crowd · ${Math.round(w * 100)}% Jev`
}

/** "crowd .78 · Jev 8.4 · fitness .81" (or just "crowd .78" before/without Jev). */
export function ScoreLine({ ad, className = '' }: { ad: Ad; className?: string }) {
  const c = crowdFitness(ad)
  const j = jevScore10(ad)
  if (c == null && j == null) return null
  const nb = (t: string) => t.replace(/ /g, '\u00a0')
  return (
    <div className={'scoreline ' + className} title={j != null ? `${ENSEMBLE_LABEL}: (1−w)·crowd + w·Jev` : 'crowd-only fitness (Jev has not scored this ad)'}>
      {c != null && nb(`crowd ${dot2(c)}`)}
      {j != null ? (
        <>
          {' · '}
          <span className="jv">{nb(`Jev ${j.toFixed(1)}`)}</span>
          {' · '}
          {nb('fitness ')}
          <b>{dot2(primaryFitness(ad))}</b>
        </>
      ) : (
        <span className="faint">{' · no Jev score'}</span>
      )}
    </div>
  )
}

/** "11 buy · 5 share · 4 ignore" mono line from the twins' votes on an ad. */
export function TwinVotesLine({ adId, withIgnore = false }: { adId: string; withIgnore?: boolean }) {
  const { state } = useRun()
  const v = state.twinVotes[adId]
  if (!v) return null
  return (
    <div className="votesline" title="Simulated digital twins (AI-synthesised, not real people): what each would do">
      <span className="b">{v.buy} buy</span> · <span className="s">{v.share} share</span>
      {withIgnore && <> · <span>{v.ignore} ignore</span></>}
    </div>
  )
}

const VERDICT_TEXT: Record<string, string> = { pass: 'pass', concerns: 'concerns', rethink: 'rethink' }

export function VerdictPill({ verdict }: { verdict: string }) {
  return <span className={`jev-pill v-${verdict}`}>{VERDICT_TEXT[verdict] ?? verdict}</span>
}

/** Research gate: Jev's feasibility verdict on the idea + derived brief (event jev_feasibility). */
export function JevFeasibilityCard() {
  const { state } = useRun()
  const f = state.jev_feasibility
  const researching = state.status === 'researching'
  const failed = state.logs.some((l) => l.jev_fallback && !l.island)
  if (!f) {
    if (researching || state.status === 'awaiting_research_approval')
      return (
        <div className="panel jev-card pending">
          <div className="mono-meta">Jev's verdict · feasibility</div>
          <p className="verdict-q faint">
            {failed
              ? 'Jev was unavailable — the gate opened without a feasibility verdict.'
              : researching
                ? 'Jev reads the brief once the research is in — blind to how the ads will be bred.'
                : 'Jev is weighing the idea…'}
          </p>
          {!failed && <div className="jev-skel" aria-hidden="true"><i /><i /><i /></div>}
        </div>
      )
    return null
  }
  return (
    <div className="panel jev-card arrive">
      <div className="jev-score">
        <div className="jev-big">{f.score.toFixed(1)}</div>
        <div className="mono-meta">Jev on feasibility</div>
        <VerdictPill verdict={f.verdict} />
      </div>
      <div className="col" style={{ gap: '0.7rem', minWidth: 0 }}>
        <div className="row wrap" style={{ gap: '0.6rem' }}>
          <h4 className="jev-h">Jev's verdict</h4>
          <span className="mono-meta">independent judge agent · never sees the breeding rationale</span>
        </div>
        {f.quote && <p className="verdict-q">“{f.quote}”</p>}
        <div className="jev-lists">
          {f.reasons.length > 0 && (
            <div>
              <div className="caps">Reasons</div>
              <ul>
                {f.reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}
          {f.risks.length > 0 && (
            <div>
              <div className="caps">Risks</div>
              <ul className="risks">
                {f.risks.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
        <div className="row wrap" style={{ gap: '0.6rem' }}>
          <SourceBadge kind="jev" label={SOURCE_LABELS.jev} simulated />
          <span className="mono-meta">{f.model || 'model unknown'}{f.cost_usd ? ` · ${fmtUsd(f.cost_usd)}` : ''}</span>
        </div>
      </div>
    </div>
  )
}

const METRICS: [keyof NonNullable<RunState['jev'][string]>['metrics'], string][] = [
  ['strategy_fit', 'Strategy fit'],
  ['originality', 'Originality'],
  ['believability', 'Believability'],
  ['claim_risk', 'Claim safety'],
]

/** Ad modal: Jev's four metric bars + quote. */
export function JevSection({ ad }: { ad: Ad }) {
  const { state } = useRun()
  const v = state.jev[ad.id]
  const j = jevScore10(ad)
  const fell = state.logs.find((l) => l.jev_fallback && l.island === ad.island && (l.generation == null || l.generation === ad.generation))
  if (!v && j == null) {
    if (!fell) return null
    return (
      <div className="jev-sec">
        <h4 className="caps muted">Jev — independent judge</h4>
        <div className="notice small">Jev unavailable — crowd-only fitness for {ad.island} (gen {ad.generation}).</div>
      </div>
    )
  }
  return (
    <div className="jev-sec">
      <div className="row" style={{ alignItems: 'baseline', gap: '0.6rem' }}>
        <h4 className="caps muted">Jev — independent judge</h4>
        <span className="spacer" />
        <span className="jev-mid">{(v?.score ?? j ?? 0).toFixed(1)}</span>
        <span className="mono-meta">/10</span>
      </div>
      {v?.quote && <p className="verdict-q" style={{ fontSize: 17 }}>“{v.quote}”</p>}
      {v && (
        <div className="jev-bars">
          {METRICS.map(([k, label]) => (
            <div key={k} style={{ display: 'contents' }}>
              <span className="k" title={k === 'claim_risk' ? 'claim_risk — higher = safer' : k}>
                {label}
              </span>
              <span className="bar">
                <i style={{ width: `${Math.max(0, Math.min(10, v.metrics[k])) * 10}%` }} />
              </span>
              <span className="n">{v.metrics[k].toFixed(1)}</span>
            </div>
          ))}
        </div>
      )}
      <ScoreLine ad={ad} />
      <div className="row wrap" style={{ gap: '0.5rem' }}>
        <SourceBadge kind="jev" label={SOURCE_LABELS.jev} simulated />
        {v?.model && <span className="mono-meta">{v.model}</span>}
      </div>
    </div>
  )
}

/**
 * Finals / Winner: Jev's verdict for one ad with the big serif numbers
 * "8.4 Jev score · .78 crowd score · .81 fitness". Falls back (honestly labelled) to the crowd's best quote.
 */
export function JevVerdictPanel({ ad, extra, compact = false }: { ad: Ad; extra?: React.ReactNode; compact?: boolean }) {
  const { state } = useRun()
  const v = state.jev[ad.id]
  const j = jevScore10(ad)
  const c = crowdFitness(ad)
  const w = jevW(state)
  if (j == null) {
    const quote = [...(state.reactions[ad.id] ?? [])].filter((r) => r.quote && r.judge_kind !== 'jev').sort((a, b) => b.score - a.score)[0]
    return (
      <div className={compact ? 'score-col jev-panel' : 'card-p jev-panel'}>
        <h4>The crowd's verdict</h4>
        <p className="tiny muted" style={{ margin: 0 }}>Jev has not scored this ad — crowd-only fitness.</p>
        {quote?.quote && <p className="verdict-q">“{quote.quote}”</p>}
        <div className="nums">
          <span>
            <b>{dot2(c)}</b>crowd score
          </span>
          {extra}
        </div>
        {quote ? <SourceBadge kind={quote.judge_kind} label={quote.judge} simulated={quote.simulated} /> : <SourceBadge kind="local_crowd" label="Simulated crowd" simulated />}
      </div>
    )
  }
  return (
    <div className={compact ? 'score-col jev-panel' : 'card-p jev-panel'}>
      <h4>Jev's verdict</h4>
      {v?.quote && <p className="verdict-q">“{v.quote}”</p>}
      <div className="nums">
        <span>
          <b>{j.toFixed(1)}</b>Jev score
        </span>
        <span>
          <b>{dot2(c)}</b>crowd score
        </span>
        <span>
          <b>{dot2(primaryFitness(ad))}</b>fitness
        </span>
        {extra}
      </div>
      <div className="tiny muted">
        {ENSEMBLE_LABEL}: {weightCaption(w).toLowerCase()} · both judges are AI or simulated
      </div>
      <SourceBadge kind="jev" label={SOURCE_LABELS.jev} simulated />
    </div>
  )
}

/** "Jev unavailable — crowd-only fitness for <island>" notices (log.jev_fallback). */
export function JevFallbackNotices({ island, generation }: { island?: string; generation?: number }) {
  const { state } = useRun()
  const ls = state.logs.filter(
    (l) => l.jev_fallback && (island == null || l.island === island) && (generation == null || l.generation == null || l.generation === generation),
  )
  if (!ls.length) return null
  return (
    <>
      {ls.map((l) => (
        <div key={l.seq} className="jev-fallback" title={l.message}>
          Jev unavailable — crowd-only fitness for {l.island ?? 'the feasibility check'}
          {l.generation != null ? ` (gen ${l.generation})` : ''}
        </div>
      ))}
    </>
  )
}
