import { useEffect, useState } from 'react'
import { api } from '../api'
import { useRun } from '../state/context'
import { childrenOf, inspirationsOf, lessonsUsedBy } from '../state/reducer'
import { GENE_KEYS, type Reaction } from '../types'
import { GENE_LABEL, KILLER_LABEL, ORIGIN_LABEL, fmtPct, fmtUsd, islandColor } from '../theme'
import { AdVisual, LessonCard, ProviderBadge, SourceBadge } from './bits'
import { CategoryChip, SourceRefs, useSourceIndex } from '../screens/ResearchScreen'
import { useAction } from './useAction'
import { JevSection, TwinVotesLine, fitnessKeyLabel, fitnessKeyValue } from './jev'
import { HonestyLabel, VideoPlayer, adVideo } from './WinnerVideo'

export function AdModal({ adId, onClose }: { adId: string; onClose: () => void }) {
  const { state, openAd, readOnly, runId } = useRun()
  const ad = state.ads[adId]
  const [reason, setReason] = useState('')
  const act = useAction()
  const srcIdx = useSourceIndex()

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  if (!ad) return null
  const c = islandColor(ad.island)
  const reactions = state.reactions[ad.id] ?? []
  const verdicts = state.verdicts[ad.id] ?? []
  const kids = childrenOf(state, ad.id)
  const byKind: Record<string, Reaction[]> = {}
  for (const r of reactions) (byKind[r.judge_kind] ??= []).push(r)
  const dead = ad.status === 'dead' || ad.status === 'vetoed'
  const locked = state.brief.locked_genes
  const insp = inspirationsOf(state, ad)
  const missingInsp = (ad.inspired_by ?? []).length - insp.length
  const used = lessonsUsedBy(state, ad)
  const missingUsed = (ad.lessons_used ?? []).length - used.length
  const video = adVideo(ad)

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <button className="close ghost" onClick={onClose}>
          Close ✕
        </button>
        <div className="row" style={{ alignItems: 'baseline', gap: '1rem', marginBottom: '0.8rem' }}>
          <h2 style={{ fontSize: '2.2rem', letterSpacing: '-0.02em', textDecoration: dead ? 'line-through' : undefined, textDecorationColor: 'var(--grey)' }}>
            {ad.species_name}
          </h2>
          <span className="pill" style={{ background: 'var(--soft)', color: 'var(--ink)' }}>
            <span className="dot" style={{ background: c }} />
            {ad.island}
          </span>
          <span className="pill">gen {ad.generation}</span>
          <span className="pill">{ORIGIN_LABEL[ad.origin]}</span>
          <span className={'pill ' + (dead ? 'bad' : ad.status === 'rescued' ? 'warn' : 'ok')}>{ad.status}</span>
          <span className="mono faint">{ad.id}</span>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '320px 1fr 1fr', gap: '1.4rem' }}>
          <div className="col">
            <AdVisual ad={ad} brand={state.brief.brand} scale={0.85} />
            {video && (
              <>
                <VideoPlayer asset={video} compact />
                <HonestyLabel asset={video} />
              </>
            )}
            {ad.assets.map((a, i) => (
              <div key={i} className="tiny faint">
                {a.kind} · {a.model || 'placeholder'} · {fmtUsd(a.cost_usd)}
              </div>
            ))}
            {!readOnly && !dead && (
              <button
                className="sm"
                disabled={act.busy}
                onClick={() =>
                  act.run(async () => {
                    try {
                      return await api.render(runId, [ad.id])
                    } catch (e) {
                      const body = (e as { body?: { needs_confirmation?: boolean; estimated_usd?: number } }).body
                      if (body?.needs_confirmation && window.confirm(`Estimated ${fmtUsd(body.estimated_usd ?? 0)} — over budget. Render anyway?`))
                        return await api.render(runId, [ad.id], true)
                      throw e
                    }
                  }, 'render requested')
                }
              >
                Render key image (fal)
              </button>
            )}
            <div className="tiny faint">Attributed spend: {fmtUsd(ad.cost_usd)}</div>
            {(ad.inspired_by?.length ?? 0) > 0 && (
              <div className="inspired">
                <h4 className="caps muted" style={{ marginTop: '0.6rem' }}>
                  📎 Inspired by — {ad.inspired_by.length} research finding{ad.inspired_by.length === 1 ? '' : 's'}
                </h4>
                {insp.map((f) => (
                  <div key={f.id} className={'finding' + (f.dropped ? ' dropped' : '')}>
                    <div className="f-text">{f.text}</div>
                    <div className="row wrap f-meta">
                      <CategoryChip category={f.category} />
                      <span className="tiny" style={{ color: islandColor(f.island) }}>
                        {f.island ?? 'all markets'}
                      </span>
                      <ProviderBadge provider={f.provider} />
                      <SourceRefs ids={f.source_ids ?? []} num={srcIdx.num} byId={srcIdx.byId} />
                    </div>
                  </div>
                ))}
                {missingInsp > 0 && <div className="tiny faint">{missingInsp} finding id(s) not in this run's dossier (prior runs' insights).</div>}
              </div>
            )}
            {(ad.lessons_used?.length ?? 0) > 0 && (
              <div className="col" style={{ gap: '0.45rem' }}>
                <h4 className="caps muted" style={{ marginTop: '0.6rem' }}>
                  🧬 Lessons used — {ad.lessons_used!.length} from earlier runs
                </h4>
                {used.map((l) => (
                  <LessonCard key={l.id} lesson={l} compact={false} />
                ))}
                {missingUsed > 0 && <div className="tiny faint">{missingUsed} lesson id(s) not loaded in this run.</div>}
                <div className="tiny faint">
                  <span className="sim-tag">SIM</span> lessons are learned from simulated-crowd runs, not real people.
                </div>
              </div>
            )}
          </div>

          <div className="col">
            <h3 style={{ fontSize: '1.9rem', lineHeight: 1.08, letterSpacing: '-0.02em' }}>{ad.headline}</h3>
            <p style={{ fontSize: '1.05rem', margin: 0 }}>{ad.script}</p>
            <h4 className="caps muted" style={{ marginTop: '0.6rem' }}>
              Genome — 8 genes
            </h4>
            <div className="genome-table">
              {GENE_KEYS.map((k) => (
                <div key={k} style={{ display: 'contents' }}>
                  <div className="k">{GENE_LABEL[k]}</div>
                  <div>
                    {ad.genome[k]}{' '}
                    {ad.mutated_genes.includes(k) && <span className="gene mut">mutated</span>}{' '}
                    {k in locked && <span className="gene lock">locked</span>}
                  </div>
                </div>
              ))}
            </div>
            <div className="row wrap small" style={{ marginTop: '0.6rem' }}>
              <span className="muted">Parents:</span>
              {ad.parents.length === 0 && <span className="faint">none (seeded)</span>}
              {ad.parents.map((p) => (
                <a key={p} href="#" onClick={(e) => (e.preventDefault(), openAd(p))} className="species">
                  {state.ads[p]?.species_name ?? p}
                </a>
              ))}
            </div>
            <div className="row wrap small">
              <span className="muted">Children:</span>
              {kids.length === 0 && <span className="faint">none</span>}
              {kids.map((k) => (
                <a key={k.id} href="#" onClick={(e) => (e.preventDefault(), openAd(k.id))} className="species">
                  {k.species_name} <span className="faint">(g{k.generation})</span>
                </a>
              ))}
            </div>
          </div>

          <div className="col">
            {dead && (
              <div className="plaque">
                <div className="caps">
                  Autopsy — {ad.killed_by ? KILLER_LABEL[ad.killed_by] : 'cause unknown'}
                </div>
                <div style={{ fontSize: '1.1rem', marginTop: '0.3rem' }}>{ad.cause_of_death ?? 'no cause recorded'}</div>
              </div>
            )}
            <JevSection ad={ad} />
            <h4 className="caps muted">Scores by judge</h4>
            {Object.keys(ad.fitness).length === 0 && <div className="faint small">Not judged (yet).</div>}
            {Object.entries(ad.fitness)
              .sort(([a], [b]) => Number(a === 'ensemble') - Number(b === 'ensemble'))
              .map(([k, v]) => (
                <div key={k} className="row" style={{ justifyContent: 'space-between', borderTop: k === 'ensemble' ? '1px dashed var(--line)' : undefined, paddingTop: k === 'ensemble' ? '0.3rem' : undefined }}>
                  <SourceBadge kind={k} label={fitnessKeyLabel(k)} />
                  <b style={{ fontSize: '1.2rem' }} className="mono">
                    {fitnessKeyValue(k, v)}
                    {k === 'jev' && <span className="faint tiny">/10</span>}
                  </b>
                </div>
              ))}
            <TwinVotesLine adId={ad.id} withIgnore />
            {verdicts.length > 0 && (
              <>
                <h4 className="caps muted">Predators</h4>
                {verdicts.map((v, i) => (
                  <div key={i} className="small">
                    <SourceBadge kind={v.predator} />{' '}
                    <b style={{ color: v.verdict === 'kill' ? 'var(--danger)' : 'var(--ok)' }}>{v.verdict.toUpperCase()}</b>{' '}
                    <span className="muted">{v.reason}</span>
                  </div>
                ))}
              </>
            )}
            {Object.entries(byKind).map(([kind, rs]) => (
              <div key={kind}>
                <h4 className="caps muted">
                  Voices — <SourceBadge kind={kind} label={rs[0].judge} simulated={rs[0].simulated} />
                </h4>
                {rs.slice(0, 6).map((r, i) => (
                  <div className="quote" key={i}>
                    {r.quote && <div>“{r.quote}”</div>}
                    <div className="who">
                      {r.persona ?? 'anonymous'} · {r.simulated ? 'simulated' : 'real'} · score {fmtPct(r.score)}
                      {r.provenance ? ` · ${r.provenance}` : ''}
                    </div>
                    {Object.keys(r.metrics).length > 0 && (
                      <div className="tiny faint">
                        {Object.entries(r.metrics)
                          .map(([m, x]) => `${m} ${typeof x === "number" && Math.abs(x) <= 1 && !/(size|base|count|^n$)/.test(m) ? fmtPct(x) : x}`)
                          .join(' · ')}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ))}

            {!readOnly && (
              <div className="col" style={{ marginTop: '0.6rem', borderTop: '1px dashed var(--line)', paddingTop: '0.6rem' }}>
                <input placeholder="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
                <div className="row">
                  <button
                    className="primary"
                    disabled={act.busy || ad.status === 'rescued'}
                    onClick={() => act.run(() => api.rescue(runId, ad.id, reason || 'breeder rescue'), 'rescued')}
                  >
                    Rescue
                  </button>
                  <button
                    className="danger"
                    disabled={act.busy || ad.status === 'vetoed' || ad.status === 'dead'}
                    onClick={() => act.run(() => api.veto(runId, ad.id, reason || 'breeder veto'), 'lineage vetoed')}
                  >
                    Veto lineage
                  </button>
                </div>
                {act.error && <div className="error">{act.error}</div>}
                {act.msg && <div className="notice">{act.msg}</div>}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
