import { useEffect, useState } from 'react'
import type { Ad, Genome } from '../types'
import { GENE_KEYS, RESEARCH_PROVIDER_LABELS, SOURCE_LABELS, primaryFitness, primaryFitnessKind } from '../types'
import { GENE_LABEL, ORIGIN_LABEL, fmtPct, islandColor } from '../theme'
import { api, autoResearchProvider, type Health } from '../api'
import { useRun } from '../state/context'
import type { RunState } from '../state/reducer'

/** Every score shows where it came from (honesty rule). */
export function SourceBadge({ kind, label, simulated }: { kind?: string | null; label?: string | null; simulated?: boolean }) {
  const text = label ?? (kind ? SOURCE_LABELS[kind] ?? kind : 'unscored')
  const sim = simulated ?? !(kind === 'brox' || kind === 'room_vote')
  return (
    <span className="src" title={text}>
      {sim ? <span className="sim">SIM</span> : <span className="real">REAL</span>}
      <span>{text}</span>
    </span>
  )
}

export function FitnessBar({ ad }: { ad: Ad }) {
  const kind = primaryFitnessKind(ad)
  const v = primaryFitness(ad)
  const color = islandColor(ad.island)
  return (
    <div className="fit">
      <div className="bar">
        <div style={{ width: `${kind ? Math.round(v * 100) : 0}%`, background: color }} />
      </div>
      <div className="lbl">
        <SourceBadge kind={kind} label={kind ? SOURCE_LABELS[kind] : 'not yet judged'} simulated />
        <span className="v">{kind ? fmtPct(v) : '—'}</span>
      </div>
    </div>
  )
}

const CARD_GENES = ['emotion', 'format', 'visual_motif', 'audience_lens'] as const

export function GeneChips({
  genome,
  mutated = [],
  locked = {},
  keys,
}: {
  genome: Genome
  mutated?: string[]
  locked?: Record<string, string>
  keys?: readonly string[]
}) {
  return (
    <div className="genes">
      {(keys ?? GENE_KEYS).map((k) => (
        <span
          key={k}
          className={'gene' + (mutated.includes(k) ? ' mut' : '') + (k in locked ? ' lock' : '')}
          title={`${GENE_LABEL[k]}: ${genome[k as keyof Genome]}`}
        >
          <b>{GENE_LABEL[k].slice(0, 3).toUpperCase()}</b>
          {genome[k as keyof Genome]}
        </span>
      ))}
    </div>
  )
}

export function statusClass(s: RunState, ad: Ad): string {
  const cls: string[] = [ad.status]
  const sel = s.selection[ad.generation]?.[ad.island]
  if (ad.status === 'alive' && sel && (sel.elites.includes(ad.id) || sel.parents.includes(ad.id))) cls.push('survivor')
  if (s.finals.finalist_ids.includes(ad.id)) cls.push('finalist')
  return cls.join(' ')
}

export function AdCard({ ad }: { ad: Ad }) {
  const { state, openAd, selectAd, selectedAdId } = useRun()
  const parents = ad.parents.map((p) => state.ads[p]?.species_name ?? p)
  const dead = ad.status === 'dead' || ad.status === 'vetoed'
  return (
    <div
      className={`card ${statusClass(state, ad)}${selectedAdId === ad.id ? ' selected' : ''}`}
      style={{ ['--ic' as string]: islandColor(ad.island) }}
      onClick={() => {
        selectAd(ad.id)
        openAd(ad.id)
      }}
    >
      <div className="sp">{ad.species_name}</div>
      <div className="meta">
        <span className="pill">{ORIGIN_LABEL[ad.origin] ?? ad.origin}</span>
        {ad.status === 'rescued' && <span className="pill warn">rescued</span>}
        {ad.status === 'vetoed' && <span className="pill bad">vetoed</span>}
        {ad.assets.length > 0 && <span className="pill">rendered</span>}
        {(ad.inspired_by?.length ?? 0) > 0 && (
          <span className="pill insp" title={`Inspired by ${ad.inspired_by.length} research finding(s)`}>
            📎 {ad.inspired_by.length}
          </span>
        )}
      </div>
      <div className="hl">{ad.headline}</div>
      <GeneChips genome={ad.genome} mutated={ad.mutated_genes} locked={state.brief.locked_genes} keys={CARD_GENES} />
      {parents.length > 0 && <div className="lineage">↳ {parents.join(' × ')}</div>}
      {!dead && <FitnessBar ad={ad} />}
      {dead && ad.cause_of_death && <div className="death-tag" title={ad.cause_of_death}>✝ {ad.cause_of_death}</div>}
    </div>
  )
}

/** Typographic poster used when no render exists (or a render fails to load). */
export function Poster({ ad, brand, scale = 1 }: { ad: Ad; brand?: string; scale?: number }) {
  const c = islandColor(ad.island)
  return (
    <div
      className="poster"
      style={{
        fontSize: `${scale}rem`,
        background: `radial-gradient(120% 80% at 20% 0%, ${c}55, transparent 60%), linear-gradient(160deg, #2a2118, #0f0c08 70%)`,
        border: `1px solid ${c}88`,
      }}
    >
      <div className="p-sp">{ad.species_name}</div>
      <div>
        <div className="p-hl">{ad.headline}</div>
        <div style={{ fontSize: '0.8em', marginTop: '0.8em', opacity: 0.85, fontStyle: 'italic' }}>{ad.genome.visual_motif}</div>
      </div>
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-end' }}>
        <div className="p-cta" style={{ color: c }}>
          {ad.genome.cta}
        </div>
        <div className="p-brand">{brand ?? ''}</div>
      </div>
    </div>
  )
}

export function AdVisual({ ad, brand, scale }: { ad: Ad; brand?: string; scale?: number }) {
  const img = [...ad.assets].reverse().find((a) => a.kind === 'image')
  const [failed, setFailed] = useState(false)
  useEffect(() => setFailed(false), [img?.url])
  if (!img || failed) return <Poster ad={ad} brand={brand} scale={scale} />
  return <img className="ad-img" src={img.url} alt={ad.headline} onError={() => setFailed(true)} />
}

export function FeedTicker() {
  const { state } = useRun()
  const items = state.feed.slice(-25)
  return (
    <div className="ticker">
      <div className="label">
        <span className="caps">Feed</span>
        <span className="src">
          <span className="sim">SIMULATED</span>
        </span>
      </div>
      {items.length === 0 ? (
        <span className="faint small" style={{ paddingLeft: '1rem' }}>
          simulated chatter appears here while the crowd judges…
        </span>
      ) : (
        <div className="track">
          {items.map((p) => (
            <span className="item" key={p.seq}>
              <span className="dot" style={{ background: islandColor(p.island), marginRight: '0.4rem' }} />
              <b>{p.actor}</b> <span className="faint">{p.action}</span> “{p.text}”{' '}
              <span className="faint species">on {state.ads[p.ad_id]?.species_name ?? p.ad_id}</span>
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

export function HealthBadges({ health, error }: { health: Health | null; error?: string | null }) {
  if (error || !health)
    return (
      <div className="row wrap">
        <span className="pill bad">backend offline{error ? '' : '…'}</span>
      </div>
    )
  return (
    <div className="row wrap">
      <span className={'pill ' + (health.llm === 'anthropic' ? 'ok' : 'warn')}>
        LLM: {health.llm === 'anthropic' ? 'Claude' : 'MOCK (offline)'}
      </span>
      <span className={'pill ' + (health.genebank === 'turingdb' ? 'ok' : 'warn')}>
        Gene bank: {health.genebank === 'turingdb' ? 'TuringDB' : 'memory'}
      </span>
      <span className={'pill ' + (health.fal ? 'ok' : 'warn')}>fal: {health.fal ? 'on' : 'placeholder'}</span>
      <span className={'pill ' + (health.mirofish ? 'ok' : 'warn')}>
        MiroFish: {health.mirofish ? 'up' : 'off → LLM panel'}
      </span>
      <span className={'pill ' + (health.firecrawl ? 'ok' : 'warn')}>
        Firecrawl: {health.firecrawl ? 'on' : 'no key'}
      </span>
      {(() => {
        const p = autoResearchProvider(health)
        if (!p) return null
        return (
          <span className={'pill ' + (p === 'firecrawl' || p === 'claude_web_search' ? 'ok' : p === 'model_knowledge' ? 'warn' : 'bad')} title={RESEARCH_PROVIDER_LABELS[p] ?? p}>
            Research (auto): {RESEARCH_PROVIDER_LABELS[p] ?? p}
          </span>
        )
      })()}
    </div>
  )
}

export function useHealth() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    api
      .health()
      .then((h) => alive && setHealth(h))
      .catch((e) => alive && setError(String(e)))
    return () => {
      alive = false
    }
  }, [])
  return { health, error }
}

export function IslandDot({ island }: { island: string }) {
  return <span className="dot" style={{ background: islandColor(island) }} />
}

/** Research provider badge (honesty rule): sourced web research vs UNSOURCED model knowledge vs SYNTHETIC sample. */
export function ProviderBadge({ provider, compact = false }: { provider?: string | null; compact?: boolean }) {
  const p = provider ?? 'synthetic'
  const label = RESEARCH_PROVIDER_LABELS[p] ?? p
  const kind = p === 'model_knowledge' ? 'unsourced' : p === 'synthetic' ? 'synthetic' : 'sourced'
  const tag = kind === 'unsourced' ? 'UNSOURCED' : kind === 'synthetic' ? 'SYNTHETIC' : 'WEB'
  return (
    <span className={`prov prov-${kind}`} title={label}>
      <b>{tag}</b>
      {!compact && <span>{label}</span>}
    </span>
  )
}

export function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url.slice(0, 40)
  }
}
