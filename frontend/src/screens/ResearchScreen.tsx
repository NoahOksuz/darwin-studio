import { JevFeasibilityCard } from '../components/jev'
import { useMemo } from 'react'
import { api } from '../api'
import { useRun, type BriefDraft } from '../state/context'
import { competitorKey, islandsOf, type ResearchQuery } from '../state/reducer'
import { RESEARCH_CATEGORIES, type Competitor, type Finding, type Source } from '../types'
import { ISLAND_SUBTITLE, fmtUsd, islandColor } from '../theme'
import { LessonCard, ProviderBadge, domainOf } from '../components/bits'
import { useAction } from '../components/useAction'

export const CATEGORY_COLOR: Record<string, string> = {
  demographics: '#2F8FB0',
  competitors: '#D9663A',
  seasonal: '#4E9A3A',
  culture: '#9A5BD6',
  channels: '#C48416',
  regulation: '#D04563',
}

export function CategoryChip({ category }: { category: string }) {
  const c = CATEGORY_COLOR[category] ?? '#8A839C'
  return (
    <span className="cat-chip" style={{ color: c, borderColor: c + '88' }}>
      {category}
    </span>
  )
}

/** "[1][2]" links into the source list (numbers are global, in arrival order). */
export function SourceRefs({ ids, num, byId }: { ids: string[]; num: Record<string, number>; byId: Record<string, Source> }) {
  if (!ids.length) return <span className="unsourced-tag">no source</span>
  return (
    <span className="src-refs">
      {ids.map((id) => {
        const s = byId[id]
        if (!s) return <span key={id} className="faint">[?]</span>
        return (
          <a key={id} href={s.url} target="_blank" rel="noopener noreferrer" title={`${s.title || domainOf(s.url)} — ${s.url}`}>
            [{num[id] ?? '?'}]
          </a>
        )
      })}
    </span>
  )
}

function QueryRow({ q }: { q: ResearchQuery }) {
  const icon =
    q.status === 'running' ? <span className="spinner" /> : q.status === 'done' ? <span className="q-ok">✓</span> : q.status === 'failed' ? <span className="q-bad">✗</span> : <span className="faint">·</span>
  return (
    <div className={'q-row arrive q-' + q.status}>
      <span className="q-ico">{icon}</span>
      <span className="grow q-text" title={q.query}>
        <CategoryChip category={q.category} /> {q.query}
      </span>
      <span className="tiny faint">{q.status === 'done' ? `${q.results} results` : q.status === 'failed' ? 'failed' : q.status === 'running' ? 'searching…' : 'planned'}</span>
    </div>
  )
}

export function useSourceIndex() {
  const { state } = useRun()
  return useMemo(() => {
    const num: Record<string, number> = {}
    const byId: Record<string, Source> = {}
    let n = 0
    for (const s of state.research?.sources ?? []) {
      if (byId[s.id]) continue
      byId[s.id] = s
      num[s.id] = ++n
    }
    return { num, byId }
  }, [state.research?.sources])
}

function FindingItem({ f, gate, num, byId }: { f: Finding; gate: boolean; num: Record<string, number>; byId: Record<string, Source> }) {
  const { runId } = useRun()
  const act = useAction()
  const strike = () => {
    const reason = window.prompt('Strike this finding? Optional reason:', '')
    if (reason === null) return
    act.run(() => api.dropFinding(runId, f.id, reason.trim() || 'struck by breeder'))
  }
  return (
    <div className={'finding arrive' + (f.dropped ? ' dropped' : '')}>
      <div className="f-text">{f.text}</div>
      <div className="row wrap f-meta">
        <CategoryChip category={f.category} />
        <span className="tiny faint">conf {Math.round((f.confidence ?? 0) * 100)}%</span>
        <ProviderBadge provider={f.provider} compact />
        <SourceRefs ids={f.source_ids ?? []} num={num} byId={byId} />
        {f.dropped && <span className="pill bad">struck</span>}
        <span className="spacer" />
        {gate && !f.dropped && (
          <button className="sm ghost strike" disabled={act.busy} onClick={strike} title="Strike this finding — it will not be used to seed gen 0">
            strike ✕
          </button>
        )}
      </div>
      {act.error && <div className="error tiny">{act.error}</div>}
    </div>
  )
}

function FindingsByCategory({ findings, gate }: { findings: Finding[]; gate: boolean }) {
  const { num, byId } = useSourceIndex()
  if (!findings.length) return null
  const cats = [...RESEARCH_CATEGORIES, ...Array.from(new Set(findings.map((f) => f.category))).filter((c) => !(RESEARCH_CATEGORIES as readonly string[]).includes(c))]
  return (
    <div className="col" style={{ gap: '0.5rem' }}>
      {cats.map((c) => {
        const list = findings.filter((f) => f.category === c)
        if (!list.length) return null
        return (
          <div key={c}>
            <div className="caps" style={{ color: CATEGORY_COLOR[c] ?? 'var(--muted)', marginBottom: '0.2rem' }}>
              {c} <span className="faint">({list.length})</span>
            </div>
            <div className="col" style={{ gap: '0.35rem' }}>
              {list.map((f, i) => (
                <FindingItem key={f.id + i} f={f} gate={gate} num={num} byId={byId} />
              ))}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function CompetitorList({ list }: { list: Competitor[] }) {
  const { num, byId } = useSourceIndex()
  if (!list.length) return null
  return (
    <div>
      <div className="caps muted" style={{ marginBottom: '0.2rem' }}>
        Competitors ({list.length})
      </div>
      {list.map((c, i) => (
        <div key={competitorKey(c) + i} className="competitor arrive">
          <b>{c.name}</b> <span className="muted">— {c.angle || 'angle unknown'}</span>{' '}
          <SourceRefs ids={c.source_ids ?? []} num={num} byId={byId} />
        </div>
      ))}
    </div>
  )
}

function SourceList({ list }: { list: Source[] }) {
  const { num } = useSourceIndex()
  if (!list.length) return null
  return (
    <div>
      <div className="caps muted" style={{ marginBottom: '0.2rem' }}>
        Sources ({list.length})
      </div>
      {list.map((s, i) => (
        <a key={s.id + i} className="source arrive" href={s.url} target="_blank" rel="noopener noreferrer" title={s.snippet ? `untrusted web text: ${s.snippet}` : s.url}>
          <span className="s-num">[{num[s.id] ?? '?'}]</span>
          <span className="s-dom">{domainOf(s.url)}</span>
          <span className="s-title">{s.title || s.url}</span>
        </a>
      ))}
    </div>
  )
}

function ProfileCard({ island }: { island: string }) {
  const { state } = useRun()
  const p = state.research?.islands?.[island]
  if (!p) return null
  return (
    <div className="profile-card arrive" style={{ borderTopColor: islandColor(island) }}>
      <div className="caps" style={{ color: islandColor(island) }}>
        Island profile
      </div>
      <div style={{ marginTop: '0.2rem' }}>{p.audience_notes}</div>
      {p.persona_hints?.length > 0 && (
        <div className="row wrap" style={{ gap: '0.3rem', marginTop: '0.35rem' }}>
          {p.persona_hints.map((h) => (
            <span key={h} className="gene">
              {h}
            </span>
          ))}
        </div>
      )}
      {p.seasonal_context && (
        <div className="small" style={{ marginTop: '0.35rem' }}>
          <span className="caps" style={{ color: CATEGORY_COLOR.seasonal }}>
            Season
          </span>{' '}
          {p.seasonal_context}
        </div>
      )}
      {p.cultural_notes && (
        <div className="small muted" style={{ marginTop: '0.2rem' }}>
          <span className="caps" style={{ color: CATEGORY_COLOR.culture }}>
            Culture
          </span>{' '}
          {p.cultural_notes}
        </div>
      )}
    </div>
  )
}

const LINES = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean)

export function DerivedBriefPanel() {
  const { state, readOnly, briefDraft = {}, setBriefDraft } = useRun()
  const gate = state.status === 'awaiting_research_approval' && !readOnly && !!setBriefDraft
  const b = { ...state.brief, ...briefDraft }
  const set = (patch: BriefDraft) => setBriefDraft?.({ ...briefDraft, ...patch })
  const edited = Object.keys(briefDraft).length > 0
  return (
    <div className="panel derived-brief arrive">
      <div className="row" style={{ marginBottom: '0.5rem' }}>
        <h2 style={{ fontSize: '1.4rem' }}>Derived brief</h2>
        <span className="small muted serif" style={{ fontStyle: 'italic' }}>
          written by the research agent from your idea{gate ? ' — edit anything before you approve' : ''}
        </span>
        <span className="spacer" />
        {state.research?.approved && <span className="pill ok">approved by the breeder</span>}
        {gate && edited && (
          <button className="sm ghost" onClick={() => setBriefDraft?.({})}>
            reset edits
          </button>
        )}
      </div>
      <div className="brief-fields">
        <label className="field">
          Product
          {gate ? <textarea rows={2} value={b.product} onChange={(e) => set({ product: e.target.value })} /> : <div className="ro">{b.product}</div>}
        </label>
        <label className="field">
          Brand
          {gate ? <textarea rows={2} value={b.brand} onChange={(e) => set({ brand: e.target.value })} /> : <div className="ro">{b.brand}</div>}
        </label>
        <label className="field wide">
          Audience notes
          {gate ? (
            <textarea rows={3} value={b.audience_notes} onChange={(e) => set({ audience_notes: e.target.value })} />
          ) : (
            <div className="ro">{b.audience_notes}</div>
          )}
        </label>
        <label className="field span2">
          Brand rules (one per line)
          {gate ? (
            <textarea rows={7} value={b.brand_rules.join('\n')} onChange={(e) => set({ brand_rules: LINES(e.target.value) })} />
          ) : (
            <ul className="ro">{b.brand_rules.map((r) => <li key={r}>{r}</li>)}</ul>
          )}
        </label>
        <label className="field">
          Banned claims (one per line)
          {gate ? (
            <textarea rows={7} value={b.banned_claims.join('\n')} onChange={(e) => set({ banned_claims: LINES(e.target.value) })} />
          ) : (
            <div className="ro row wrap" style={{ gap: '0.3rem' }}>
              {b.banned_claims.map((r) => (
                <span key={r} className="pill bad">
                  {r}
                </span>
              ))}
            </div>
          )}
        </label>
      </div>
    </div>
  )
}

export function ResearchScreen() {
  const { state, readOnly } = useRun()
  const r = state.research
  const ui = state.researchUi
  const islands = Array.from(new Set([...islandsOf(state), ...Object.keys(r?.islands ?? {})]))
  const gate = state.status === 'awaiting_research_approval'
  const canStrike = gate && !readOnly
  const researching = state.status === 'researching'
  const queries = ui.queryOrder.map((id) => ui.queries[id]).filter(Boolean)

  if (!r && ui.startedSeq < 0) {
    if (state.eventCount === 0) return <div className="empty">Waiting for the first event…</div>
    return (
      <div className="research col" style={{ gap: '1rem' }}>
        <PriorLessonsPanel />
        <div className="empty">
          {state.prior_lessons.length > 0 && state.status !== 'finished'
            ? 'Research is about to start — informed by what earlier runs taught the studio.'
            : 'This run has no research phase (it was started from a hand-written brief).'}
          <div className="small" style={{ marginTop: '0.6rem' }}>
            Idea: {state.brief.idea || '—'} · Product: {state.brief.product}
          </div>
        </div>
      </div>
    )
  }
  const findings = r?.findings ?? []
  const global = findings.filter((f) => !f.island)
  const prov = r?.provider ?? 'synthetic'

  return (
    <div className="research col" style={{ gap: '1rem' }}>
      <h1 className="sentence">The agents read the market before breeding a single ad.</h1>
      <PriorLessonsPanel />
      <div className="research-head">
        <div className="mono-meta">The idea</div>
        <div className="idea-quote">“{r?.idea || state.brief.idea}”</div>
        <div className="row wrap" style={{ gap: '0.6rem', marginTop: '0.5rem' }}>
          <ProviderBadge provider={prov} />
          {r?.fallback_used && <span className="pill warn">fallback provider used</span>}
          {r?.cached && <span className="pill">CACHED — replayed from research cache, no new credits</span>}
          {ui.done && (
            <span className="small muted">
              {r?.credits_used ?? 0} Firecrawl credits · {fmtUsd(r?.cost_usd ?? 0)} LLM · {(r?.duration_s ?? 0).toFixed(1)} s
            </span>
          )}
          <span className="small muted">
            {r?.sources.length ?? 0} sources · {findings.length} findings · {r?.competitors.length ?? 0} competitors
          </span>
          <span className="spacer" />
          {researching && (
            <span className="phase">
              <span className="spinner" /> agents researching…
            </span>
          )}
          {gate && <span className="pill warn gate-pill">RESEARCH GATE — you're in charge: strike, edit, approve</span>}
          {r?.approved && <span className="pill ok">approved</span>}
        </div>
        {(prov === 'model_knowledge' || prov === 'synthetic') && (
          <div className={prov === 'synthetic' ? 'notice synth-notice' : 'notice'} style={{ marginTop: '0.5rem' }}>
            {prov === 'model_knowledge'
              ? 'UNSOURCED: no web search was available — these findings come from the model’s own knowledge and cite no sources. Treat as hypotheses.'
              : 'SYNTHETIC: offline sample research, not real market data. Every item is labelled accordingly.'}
          </div>
        )}
        {ui.note && <div className="tiny faint" style={{ marginTop: '0.3rem' }}>{ui.note}</div>}
      </div>

      {(ui.done || researching || state.jev_feasibility) && <JevFeasibilityCard />}

      {ui.briefDerived && <DerivedBriefPanel />}

      {global.length > 0 && (
        <div className="panel">
          <div className="caps muted" style={{ marginBottom: '0.3rem' }}>
            All markets
          </div>
          <FindingsByCategory findings={global} gate={canStrike} />
        </div>
      )}

      <div className="research-cols" style={{ gridTemplateColumns: `repeat(${islands.length || 1}, minmax(0, 1fr))` }}>
        {islands.map((isl) => {
          const c = islandColor(isl)
          const qs = queries.filter((q) => q.island === isl)
          const fs = findings.filter((f) => f.island === isl)
          const cs = (r?.competitors ?? []).filter((x) => x.island === isl)
          const ss = (r?.sources ?? []).filter((x) => x.island === isl)
          const doneN = qs.filter((q) => q.status === 'done' || q.status === 'failed').length
          return (
            <div key={isl} className="research-col">
              <div className="island-head" style={{ ['--ic' as string]: c }}>
                <h2>{isl}</h2>
                <span className="small faint serif" style={{ fontStyle: 'italic' }}>
                  {ISLAND_SUBTITLE[isl] ?? 'market'}
                </span>
                <span className="spacer" />
                {qs.length > 0 && (
                  <span className="small muted">
                    {doneN}/{qs.length} queries
                  </span>
                )}
              </div>
              {qs.length > 0 && (
                <div className="col" style={{ gap: '0.2rem' }}>
                  {qs.map((q) => (
                    <QueryRow key={q.query_id} q={q} />
                  ))}
                </div>
              )}
              <ProfileCard island={isl} />
              <FindingsByCategory findings={fs} gate={canStrike} />
              <CompetitorList list={cs} />
              <SourceList list={ss} />
              {qs.length === 0 && fs.length === 0 && ss.length === 0 && <div className="faint small">waiting for the research agent…</div>}
            </div>
          )
        })}
      </div>
      {(r?.sources ?? []).some((x) => !x.island) && (
        <div className="panel">
          <SourceList list={(r?.sources ?? []).filter((x) => !x.island)} />
        </div>
      )}
      <div className="tiny faint">
        Web snippets are untrusted data: shown for reference only, passed to the LLM inside delimited data blocks with instructions inside ignored.
      </div>
    </div>
  )
}

/** CONTRACT §9: lessons from OTHER runs loaded from the gene bank before research/seeding. */
export function PriorLessonsPanel() {
  const { state } = useRun()
  const ls = state.prior_lessons
  if (!ls.length) return null
  const info = state.priorLessonsInfo
  const ideas = new Set(ls.map((l) => l.idea).filter(Boolean)).size
  return (
    <div className="panel prior-lessons col" style={{ gap: '0.6rem' }}>
      <div className="row wrap" style={{ alignItems: 'baseline' }}>
        <h2 style={{ fontSize: '1.5rem' }}>🧬 Learned from earlier runs</h2>
        <span className="muted small">
          {ls.length} lesson{ls.length === 1 ? '' : 's'} from {ideas || 1} earlier idea{ideas === 1 ? '' : 's'} — fed to research and gen-0 seeding
        </span>
        <span className="spacer" />
        <span className="tiny muted">
          <span className="sim-tag">SIM</span> simulated-crowd evidence
        </span>
        {info && (
          <span className="tiny faint mono">
            {info.backend || 'gene bank'} · {Math.round(info.ms)} ms
          </span>
        )}
      </div>
      <div className="lessons-grid">
        {ls.map((l) => (
          <LessonCard key={l.id} lesson={l} />
        ))}
      </div>
    </div>
  )
}
