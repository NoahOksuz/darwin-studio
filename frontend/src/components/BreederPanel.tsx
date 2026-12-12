import { useEffect, useState } from 'react'
import { api } from '../api'
import { useRun } from '../state/context'
import { GENE_KEYS, displayJudge, type GeneKey } from '../types'
import { GENE_LABEL, fmtUsd, islandColor } from '../theme'
import { useAction } from './useAction'
import { weightCaption } from './jev'

function pressureText(p: number, parents: number) {
  const k = 2 + Math.round(4 * p)
  const kept = Math.max(1, Math.min(parents, Math.round(parents * (1.25 - 0.75 * p))))
  const mood = p < 0.25 ? 'Gentle — a nature reserve.' : p < 0.6 ? 'Balanced — ordinary Darwinism.' : p < 0.85 ? 'Harsh — a cold winter.' : 'Brutal — mass extinction event.'
  return `${mood} Tournament size ${k}; ~${kept} parents kept per island.`
}

export function BreederPanel() {
  const { state, readOnly, runId, selectedAdId, navigateToRun, mode, briefDraft = {}, setBriefDraft } = useRun()
  const act = useAction()
  const [reason, setReason] = useState('')
  const [pressure, setPressure] = useState(state.settings.selection_pressure)
  const [gene, setGene] = useState<GeneKey>('cta')
  const [geneValue, setGeneValue] = useState('')
  const committed = state.generations.filter((g) => g.status === 'committed').map((g) => g.index)
  const [forkGen, setForkGen] = useState<number | ''>('')

  useEffect(() => setPressure(state.settings.selection_pressure), [state.settings.selection_pressure])
  const curW = state.settings.jev_weight ?? 0.5
  const [jevWeight, setJevWeight] = useState(curW)
  useEffect(() => setJevWeight(curW), [curW])

  const gen = state.generations.find((g) => g.index === state.current_generation)
  // Jev has scored this generation -> fitness is the crowd + Jev ensemble
  const jevOn =
    Object.values(state.jev).some((v) => v.generation === state.current_generation) ||
    (gen?.ad_ids ?? []).some((id) => 'jev' in (state.ads[id]?.fitness ?? {}))
  const awaiting = state.status === 'awaiting_approval'
  const researchGate = state.status === 'awaiting_research_approval'
  const researching = state.status === 'researching'
  // only fields the breeder actually changed go into the approve patch
  const briefPatch = Object.fromEntries(
    Object.entries(briefDraft).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(state.brief[k as keyof typeof state.brief])),
  )
  const findings = state.research?.findings ?? []
  const dropped = findings.filter((f) => f.dropped).length
  const selected = selectedAdId ? state.ads[selectedAdId] : null
  const why = () => reason.trim()
  const done = () => setReason('')
  const dis = readOnly || act.busy

  return (
    <aside className="drawer">
      <section>
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h3 style={{ margin: 0 }}>The Breeder</h3>
          {readOnly && <span className="pill">read-only</span>}
        </div>
        <div className="small" style={{ marginTop: '0.4rem' }}>
          <div>
            Generation <b className="score-n" style={{ fontSize: '1.8rem' }}>{Math.max(0, state.current_generation)}</b>
            <span className="muted"> · {Math.max(0, state.current_generation) + 1} of {state.brief.generations}</span> · <span className="phase">{state.phase}</span>
          </div>
          <div className="muted">
            Status: <b>{state.status}</b>
            {(jevOn || gen?.judge_used) && (
              <>
                {' '}
                · judge:{' '}
                <b>
                  {jevOn
                    ? `Digital twin crowd + Jev (ensemble, Jev weight ${Math.round(curW * 100) / 100})`
                    : displayJudge(gen?.judge_used)}
                </b>
              </>
            )}
          </div>
        </div>
        {gen?.fallback_used && (
          <div className="notice" style={{ marginTop: '0.4rem' }}>
            MiroFish unavailable — fell back to the LLM persona panel. Scores are labelled accordingly.
          </div>
        )}
        {state.parent_run_id && (
          <div className="tiny faint" style={{ marginTop: '0.3rem' }}>
            Forked from {state.parent_run_id} at gen {state.forked_from_generation}
          </div>
        )}
      </section>

      {(researchGate || researching) && (
        <section>
          <h3>Research gate</h3>
          {researching ? (
            <div className="small muted">
              <span className="spinner" /> The research agents are working. You'll review their findings and the derived brief
              before anything is bred.
            </div>
          ) : (
            <div className="small muted">
              {findings.length - dropped} findings kept{dropped ? `, ${dropped} struck` : ''}
              {Object.keys(briefPatch).length ? ` · brief edited (${Object.keys(briefPatch).join(', ')})` : ''}. Strike findings
              and edit the derived brief on the Research tab.
            </div>
          )}
          <input
            style={{ marginTop: '0.6rem' }}
            placeholder="Reason / note for the log (optional)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            disabled={readOnly || !researchGate}
          />
          <button
            className={'primary big approve' + (researchGate && !readOnly ? ' pulse' : '')}
            style={{ marginTop: '0.6rem' }}
            disabled={dis || !researchGate}
            onClick={() =>
              act.run(
                () =>
                  api
                    .approveResearch(runId, Object.keys(briefPatch).length ? briefPatch : undefined, why() || 'research approved')
                    .then((r) => (done(), setBriefDraft?.({}), r)),
                'research approved — breeding gen 0',
              )
            }
          >
            Approve research &amp; breed gen 0
          </button>
        </section>
      )}

      <section>
        {!(researchGate || researching) && (
          <input
            placeholder="Reason for your next action (optional)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            disabled={readOnly}
          />
        )}
        {!(researchGate || researching) && (
        <button
          className={'primary big approve' + (awaiting && !readOnly ? ' pulse' : '')}
          style={{ marginTop: '0.6rem' }}
          disabled={dis || !awaiting}
          onClick={() => act.run(() => api.approve(runId, why() || undefined).then(done), 'generation approved')}
        >
          {awaiting ? `Approve generation ${state.awaiting?.generation ?? state.current_generation}` : 'Approve generation'}
        </button>
        )}
        {awaiting && state.awaiting && (
          <div className="small" style={{ marginTop: '0.5rem' }}>
            {Object.entries(state.awaiting.summary).map(([isl, s]) => (
              <div key={isl} className="row" style={{ justifyContent: 'space-between' }}>
                <span>
                  <span className="dot" style={{ background: islandColor(isl) }} /> {isl}
                </span>
                <span className="muted">
                  {s.alive} alive · {s.dead} dead · best {Math.round((s.best_fitness ?? 0) * 100)} · mean{' '}
                  {Math.round((s.mean_fitness ?? 0) * 100)}
                </span>
              </div>
            ))}
          </div>
        )}
        {act.error && <div className="error" style={{ marginTop: '0.4rem' }}>{act.error}</div>}
        {act.msg && <div className="notice" style={{ marginTop: '0.4rem' }}>{act.msg}</div>}
      </section>

      <section>
        <h3>Selected ad</h3>
        {selected ? (
          <div className="small">
            <span className="species" style={{ color: islandColor(selected.island) }}>
              {selected.species_name}
            </span>{' '}
            <span className="faint">
              ({selected.island}, g{selected.generation}, {selected.status})
            </span>
          </div>
        ) : (
          <div className="faint small">Click a card to select it.</div>
        )}
        <div className="row" style={{ marginTop: '0.4rem' }}>
          <button
            disabled={dis || !selected || selected.status === 'rescued'}
            onClick={() => selected && act.run(() => api.rescue(runId, selected.id, why() || 'breeder rescue').then(done), 'rescued')}
          >
            Rescue
          </button>
          <button
            className="danger"
            disabled={dis || !selected || selected.status === 'vetoed' || selected.status === 'dead'}
            title={selected?.status === 'dead' ? 'already dead — nothing to veto' : undefined}
            onClick={() =>
              selected &&
              act.run(
                () => api.veto(runId, selected.id, why() || 'breeder veto').then((r) => (done(), r)),
                'lineage vetoed',
              )
            }
          >
            Veto lineage
          </button>
        </div>
      </section>

      <section>
        <h3>Selection pressure</h3>
        <div className="row">
          <span className="tiny muted">gentle</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={pressure}
            disabled={readOnly}
            onChange={(e) => setPressure(Number(e.target.value))}
          />
          <span className="tiny muted">brutal</span>
          <b style={{ width: '2.6rem', textAlign: 'right' }}>{pressure.toFixed(2)}</b>
        </div>
        <div className="small muted">{pressureText(pressure, state.settings.parents_count)}</div>
        <button
          className="sm"
          style={{ marginTop: '0.4rem' }}
          disabled={dis || Math.abs(pressure - state.settings.selection_pressure) < 1e-6}
          onClick={() =>
            act.run(
              () => api.settings(runId, { selection_pressure: pressure }, why() || 'pressure change').then(done),
              'pressure set',
            )
          }
        >
          Apply pressure
        </button>
      </section>

      <section className="jev-weight">
        <h3>Jev weight</h3>
        <div className="row">
          <span className="tiny muted">crowd</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={jevWeight}
            disabled={readOnly}
            aria-label="Jev weight: 0 = crowd only, 1 = Jev only"
            onChange={(e) => setJevWeight(Number(e.target.value))}
          />
          <span className="tiny muted">Jev</span>
          <b style={{ width: '2.6rem', textAlign: 'right' }}>{jevWeight.toFixed(2)}</b>
        </div>
        <div className="cap">{weightCaption(jevWeight)}</div>
        <div className="tiny muted">fitness = (1 − w)·crowd + w·Jev. Both judges are AI or simulated.</div>
        <button
          className="sm"
          style={{ marginTop: '0.4rem' }}
          disabled={dis || Math.abs(jevWeight - curW) < 1e-6}
          onClick={() =>
            act.run(
              () => api.settings(runId, { jev_weight: jevWeight }, why() || 'Jev weight change').then(done),
              'Jev weight set',
            )
          }
        >
          Apply Jev weight
        </button>
      </section>

      <section>
        <h3>Lock a gene</h3>
        <div className="row">
          <select value={gene} onChange={(e) => setGene(e.target.value as GeneKey)} disabled={readOnly} style={{ width: '9rem' }}>
            {GENE_KEYS.map((k) => (
              <option key={k} value={k}>
                {GENE_LABEL[k]}
              </option>
            ))}
          </select>
          <input
            placeholder={selected ? selected.genome[gene] : 'value'}
            value={geneValue}
            onChange={(e) => setGeneValue(e.target.value)}
            disabled={readOnly}
          />
        </div>
        <div className="row" style={{ marginTop: '0.4rem' }}>
          <button
            className="sm"
            disabled={dis || !(geneValue.trim() || selected)}
            onClick={() => {
              const v = geneValue.trim() || (selected ? selected.genome[gene] : '')
              if (!v) return
              act.run(() => api.lockGene(runId, gene, v, why() || 'lock gene').then(() => (done(), setGeneValue(''))), `locked ${gene}`)
            }}
          >
            Lock {geneValue.trim() ? '' : selected ? "selected ad's value" : ''}
          </button>
        </div>
        <div className="col" style={{ gap: '0.3rem', marginTop: '0.4rem' }}>
          {Object.entries(state.brief.locked_genes).length === 0 && <div className="faint small">No locked genes.</div>}
          {Object.entries(state.brief.locked_genes).map(([k, v]) => (
            <div key={k} className="row small">
              <span className="gene lock">
                <b>{GENE_LABEL[k]?.slice(0, 3).toUpperCase()}</b>
                {v}
              </span>
              <span className="spacer" />
              <button
                className="sm ghost"
                disabled={dis}
                onClick={() => act.run(() => api.lockGene(runId, k, null, why() || 'unlock gene').then(done), `unlocked ${k}`)}
              >
                unlock
              </button>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h3>Rollback / fork</h3>
        <div className="row">
          <select value={forkGen} onChange={(e) => setForkGen(e.target.value === '' ? '' : Number(e.target.value))} disabled={mode !== 'live'}>
            <option value="">generation…</option>
            {committed.map((g) => (
              <option key={g} value={g}>
                after gen {g}
              </option>
            ))}
          </select>
          <button
            disabled={mode !== 'live' || act.busy || forkGen === ''}
            onClick={() =>
              forkGen !== '' &&
              act.run(async () => {
                const r = await api.fork(runId, forkGen, why() || `fork at gen ${forkGen}`)
                done()
                navigateToRun(r.run_id)
                return r
              }, 'forked')
            }
          >
            Fork
          </button>
        </div>
        <div className="tiny faint" style={{ marginTop: '0.3rem' }}>
          Starts a new run from that generation's commit; this run stays as it is.
        </div>
      </section>

      <section>
        <h3>Cost meter</h3>
        <div className="cost">{fmtUsd(state.cost_usd_total)}</div>
        <div className="tiny muted">
          {Object.entries(state.costs.byCategory)
            .map(([k, v]) => `${k} ${fmtUsd(v)}`)
            .join(' · ') || 'no spend yet'}
        </div>
      </section>

      <section>
        <h3>Breeder's log</h3>
        <div className="hlog">
          {state.humanLog.length === 0 && <div className="faint">No human actions yet.</div>}
          {[...state.humanLog].reverse().map((h) => (
            <div className="e" key={h.seq}>
              <div>{h.summary}</div>
              {h.reason && <div className="faint">“{h.reason}”</div>}
            </div>
          ))}
        </div>
      </section>

      {state.logs.some((l) => l.level !== 'info') && (
        <section>
          <h3>System notes</h3>
          {state.logs
            .filter((l) => l.level !== 'info')
            .slice(-5)
            .map((l) => (
              <div key={l.seq} className={l.level === 'error' ? 'error' : 'notice'} style={{ marginBottom: '0.3rem' }} title={l.message}>
                {l.jev_fallback ? `Jev unavailable — crowd-only fitness for ${l.island ?? 'the feasibility check'}${l.generation != null ? ` (gen ${l.generation})` : ''}` : l.message}
              </div>
            ))}
        </section>
      )}
    </aside>
  )
}
