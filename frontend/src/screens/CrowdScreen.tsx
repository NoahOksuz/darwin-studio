// Crowd tab (CONTRACT §10): the run's persistent crowd twins — simulated people stored as Twin nodes
// in TuringDB and reused across runs. NEVER real people; the honesty label stays visible.
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useRun } from '../state/context'
import { islandsOf } from '../state/reducer'
import type { Twin } from '../types'
import { ISLAND_SUBTITLE, islandColor } from '../theme'
import { dot2, numberWord } from '../components/dna'

const HONEST = 'Simulated digital twins — synthesised by AI from web research, stored as nodes in TuringDB. Not real people.'

const reused = (t: Twin, runId: string) => t.runs_seen > 1 || (!!t.created_run_id && t.created_run_id !== runId)

export function CrowdScreen() {
  const { state, openAd } = useRun()
  const [search] = useSearchParams()
  const [sel, setSel] = useState<string | null>(search.get('twin'))
  const twins = Object.values(state.twins)
  const islands = Array.from(new Set([...islandsOf(state), ...twins.map((t) => t.island)])).filter((i) => twins.some((t) => t.island === i))
  const byIsland = useMemo(() => {
    const m: Record<string, Twin[]> = {}
    for (const t of Object.values(state.twins)) (m[t.island] ??= []).push(t)
    for (const k of Object.keys(m)) m[k].sort((a, b) => b.runs_seen - a.runs_seen || a.name.localeCompare(b.name))
    return m
  }, [state.twins])
  const totals = useMemo(() => {
    const t = { buy: 0, share: 0, ignore: 0 }
    for (const v of Object.values(state.twinVotes)) {
      t.buy += v.buy
      t.share += v.share
      t.ignore += v.ignore
    }
    return t
  }, [state.twinVotes])

  if (!twins.length)
    return (
      <div className="crowd-screen">
        <span className="mono-meta">The crowd · persistent digital twins</span>
        <h1 className="sentence">The crowd hasn't gathered yet.</h1>
        <div className="twin-honesty">
          <b>SIMULATED</b>
          {HONEST}
        </div>
        <div className="empty">
          {state.status === 'researching' || state.status === 'awaiting_research_approval' || state.current_generation < 0
            ? 'Twins are assembled per market just before generation 0 is judged — some reused from earlier runs, the rest synthesised from this run’s research.'
            : 'This run has no persistent twins (it predates them, or crowd assembly fell back to the per-run persona panel).'}
        </div>
      </div>
    )

  const perMarket = Math.max(...islands.map((i) => byIsland[i]?.length ?? 0))
  const nReused = twins.filter((t) => reused(t, state.id)).length
  const selTwin = sel ? state.twins[sel] : null
  const reactions = sel ? [...(state.twinReactions[sel] ?? [])].sort((a, b) => b.seq - a.seq) : []

  return (
    <div className="crowd-screen">
      <div className="col" style={{ gap: '0.3rem' }}>
        <span className="mono-meta">
          The crowd · {twins.length} twins across {islands.length} market{islands.length === 1 ? '' : 's'} · persistent Twin nodes in TuringDB
        </span>
        <h1 className="sentence">
          {numberWord(perMarket)} twins per market.{' '}
          {nReused === 0 ? 'All of them are new to this studio.' : nReused === twins.length ? 'Every one has seen this studio before.' : 'Some have seen this studio before.'}
        </h1>
      </div>
      <div className="twin-honesty" role="note">
        <b>SIMULATED</b>
        {HONEST}
      </div>
      {totals.buy + totals.share + totals.ignore > 0 && (
        <div className="legend">
          <span>
            <i style={{ background: 'var(--amber)' }} />
            {totals.buy} would buy
          </span>
          <span>
            <i style={{ background: 'var(--violet)' }} />
            {totals.share} would share
          </span>
          <span>
            <i style={{ background: 'var(--grey)' }} />
            {totals.ignore} ignored
          </span>
          <span>across every twin × ad reaction in this run · click a twin for its reactions</span>
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: selTwin ? 'minmax(0, 1fr) 380px' : 'minmax(0, 1fr)', gap: '1.2rem', alignItems: 'start' }}>
        <div className="col" style={{ gap: '1.6rem' }}>
          {islands.map((isl) => {
            const list = byIsland[isl] ?? []
            const info = state.crowdInfo[isl]
            return (
              <section key={isl} className="crowd-island">
                <div className="island-head" style={{ ['--ic' as string]: islandColor(isl) }}>
                  <h2>{isl}</h2>
                  <span className="small faint serif" style={{ fontStyle: 'italic' }}>
                    {ISLAND_SUBTITLE[isl] ?? 'market'}
                  </span>
                  <span className="spacer" />
                  <span className="mono-meta">
                    {info ? `${info.reused} reused from the gene bank · ${info.new} new` : `${list.length} twins`}
                  </span>
                </div>
                <div className="twins">
                  {list.map((t) => {
                    const rs = state.twinReactions[t.id] ?? []
                    const old = reused(t, state.id)
                    return (
                      <button key={t.id} className={'twin' + (sel === t.id ? ' on' : '')} onClick={() => setSel(sel === t.id ? null : t.id)} title={t.provenance}>
                        <span className="nm">
                          {t.name}, {t.age_band}
                        </span>
                        <span className={'seen' + (old ? '' : ' new')}>{old ? `seen in ${t.runs_seen} runs` : 'new this run'}</span>
                        <code>
                          {t.occupation} · {t.segment}
                        </code>
                        {t.interests.length > 0 && (
                          <div className="tags">
                            {t.interests.slice(0, 4).map((x) => (
                              <span key={x}>{x}</span>
                            ))}
                          </div>
                        )}
                        {t.values && <p>Values: {t.values}</p>}
                        {rs.length > 0 && (
                          <div className="vote-dots" aria-label={`${rs.length} reactions`}>
                            {rs.slice(-24).map((r) => (
                              <i key={r.seq} className={r.would} />
                            ))}
                          </div>
                        )}
                      </button>
                    )
                  })}
                </div>
              </section>
            )
          })}
        </div>

        {selTwin && (
          <aside className="panel twin-detail" style={{ position: 'sticky', top: '1rem' }}>
            <div className="row" style={{ alignItems: 'baseline' }}>
              <span className="mono-meta" style={{ color: islandColor(selTwin.island) }}>
                {selTwin.island} · {selTwin.id}
              </span>
              <span className="spacer" />
              <button className="sm ghost" onClick={() => setSel(null)}>
                ✕
              </button>
            </div>
            <h2 style={{ fontSize: '1.9rem' }}>
              {selTwin.name}, {selTwin.age_band}
            </h2>
            <div className="small muted">
              {selTwin.occupation} · {selTwin.segment}
              {selTwin.values ? ` · values ${selTwin.values}` : ''}
            </div>
            <div className="tiny muted">
              {reused(selTwin, state.id)
                ? `Seen in ${selTwin.runs_seen} runs · first met on “${selTwin.idea_first_seen}”`
                : 'New this run — synthesised from this run’s research'}
              {selTwin.finding_ids?.length ? ` · from ${selTwin.finding_ids.length} finding(s)` : ''}
            </div>
            <div className="tiny" style={{ color: 'var(--amtext)' }}>
              <span className="sim-tag">SIM</span>
              {selTwin.provenance || HONEST}
            </div>
            <h4 className="caps muted" style={{ marginTop: '0.4rem' }}>
              Reactions in this run · {reactions.length}
            </h4>
            {reactions.length === 0 && <div className="faint small">No reactions recorded in this run yet.</div>}
            <div style={{ maxHeight: '60vh', overflow: 'auto' }}>
              {reactions.map((r) => {
                const ad = state.ads[r.ad_id]
                return (
                  <div key={r.seq} className="twin-react">
                    <span className="hl" onClick={() => ad && openAd(ad.id)}>
                      {ad?.headline ?? r.ad_id}
                    </span>
                    <span className={'would ' + r.would}>{r.would === 'ignore' ? 'ignored' : `would ${r.would}`}</span>
                    <span className="mono-meta">
                      {ad ? `${ad.species_name} · gen ${ad.generation} · ` : ''}score {dot2(r.score)}
                    </span>
                    <span />
                    {r.quote && <span className="q">“{r.quote}”</span>}
                  </div>
                )
              })}
            </div>
          </aside>
        )}
      </div>
    </div>
  )
}
