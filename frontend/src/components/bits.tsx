import { useEffect, useState } from 'react'
import type { Ad, Genome, Lesson } from '../types'
import { GENE_KEYS, RESEARCH_PROVIDER_LABELS, SOURCE_LABELS, displayJudge, primaryFitness, primaryFitnessKind } from '../types'
import { GENE_LABEL, KILLER_LABEL, ORIGIN_LABEL, islandColor } from '../theme'
import { dot2 } from './dna'
import { ENSEMBLE_LABEL, ScoreLine, TwinVotesLine } from './jev'
import { api, autoResearchProvider, type Health } from '../api'
import { useRun } from '../state/context'
import type { RunState } from '../state/reducer'

/** Every score shows where it came from (honesty rule). */
export function SourceBadge({ kind, label, simulated }: { kind?: string | null; label?: string | null; simulated?: boolean }) {
  const text = label ? displayJudge(label) : kind ? displayJudge(kind) : 'unscored'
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
  const ens = 'ensemble' in ad.fitness
  return (
    <div className="fit">
      <div className="bar">
        <div style={{ width: `${kind ? Math.round(v * 100) : 0}%`, background: color }} />
      </div>
      <div className="lbl">
        <SourceBadge kind={kind} label={ens ? ENSEMBLE_LABEL : kind ? SOURCE_LABELS[kind] : 'not yet judged'} simulated />
        {!ens && <span className="v">{kind ? dot2(v) : '—'}</span>}
      </div>
      {(ens || 'jev' in ad.fitness) && <ScoreLine ad={ad} />}
      <TwinVotesLine adId={ad.id} />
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
      <div className="hl">{ad.headline}</div>
      <GeneChips genome={ad.genome} mutated={ad.mutated_genes} locked={state.brief.locked_genes} keys={CARD_GENES} />
      <div className="meta">
        <span className="pill">{ORIGIN_LABEL[ad.origin] ?? ad.origin}</span>
        {ad.status === 'rescued' && <span className="pill warn">rescued</span>}
        {ad.status === 'vetoed' && <span className="pill bad">vetoed</span>}
        {ad.assets.length > 0 && <span className="pill">rendered</span>}
        {(ad.lessons_used?.length ?? 0) > 0 && (
          <span className="pill lessons-chip" title={`Used ${ad.lessons_used!.length} lesson(s) from earlier runs (gene bank)`}>
            🧬 {ad.lessons_used!.length}
          </span>
        )}
        {(ad.inspired_by?.length ?? 0) > 0 && (
          <span className="pill insp" title={`Inspired by ${ad.inspired_by.length} research finding(s)`}>
            📎 {ad.inspired_by.length}
          </span>
        )}
      </div>
      {parents.length > 0 && <div className="lineage">↳ {parents.join(' × ')}</div>}
      {!dead && <FitnessBar ad={ad} />}
      {dead && (
        <div className="death-tag" title={ad.cause_of_death ?? ''}>
          {ad.status === 'vetoed' ? 'vetoed' : KILLER_LABEL[ad.killed_by ?? 'selection'] ?? 'selected out'}
          {ad.cause_of_death ? ` · ${ad.cause_of_death}` : ''}
        </div>
      )}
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
        background: `radial-gradient(120% 70% at 85% 0%, ${c}33, transparent 60%), radial-gradient(90% 60% at 0% 100%, #F2A33A22, transparent 60%), var(--soft)`,
        border: `1px solid var(--line)`,
      }}
    >
      <div className="p-sp">{ad.species_name}</div>
      <div>
        <div className="p-hl">{ad.headline}</div>
        <div style={{ fontSize: '0.8em', marginTop: '0.8em', opacity: 0.85, fontStyle: 'italic' }}>{ad.genome.visual_motif}</div>
      </div>
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-end' }}>
        <div className="p-cta" style={{ background: c }}>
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

/** One lesson from the gene bank (CONTRACT §9): works/fails badge, island, evidence and the idea it came from. */
export function LessonCard({
  lesson,
  thisRun = false,
  compact = false,
  onClick,
  active = false,
}: {
  lesson: Lesson
  thisRun?: boolean
  compact?: boolean
  onClick?: () => void
  active?: boolean
}) {
  const works = lesson.polarity !== 'fails'
  const total = lesson.total ?? 0
  const wins = lesson.wins ?? 0
  const pct = total > 0 ? wins / total : 0
  return (
    <div
      className={`lesson ${works ? 'works' : 'fails'}${compact ? ' compact' : ''}${onClick ? ' clickable' : ''}${active ? ' active' : ''}`}
      onClick={onClick}
      title={lesson.id}
    >
      <div className="row" style={{ gap: '0.5rem', alignItems: 'flex-start' }}>
        <span className={`lesson-badge ${works ? 'works' : 'fails'}`}>{works ? 'WORKS' : 'FAILS'}</span>
        <span className="lesson-text">{lesson.text}</span>
      </div>
      <div className="row wrap lesson-meta">
        <span className="lesson-isl" style={{ color: islandColor(lesson.island), borderColor: islandColor(lesson.island) }}>
          {lesson.island ?? 'all markets'}
        </span>
        <span className="lesson-ev" title="evidence: matching ads that survived / matching ads (simulated crowd)">
          <span className="lesson-evbar">
            <span style={{ width: `${Math.round(pct * 100)}%` }} />
          </span>
          {wins}/{total}
        </span>
        {lesson.gene_key && (
          <span className="tiny faint">
            {GENE_LABEL[lesson.gene_key] ?? lesson.gene_key}
            {lesson.gene_value ? `: ${lesson.gene_value}` : ''}
          </span>
        )}
        {thisRun && <span className="pill ok lesson-new">learned this run</span>}
      </div>
      {!compact && lesson.idea && (
        <div className="tiny faint lesson-idea" title={lesson.run_id}>
          from “{lesson.idea}”
        </div>
      )}
    </div>
  )
}
