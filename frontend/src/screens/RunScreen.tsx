import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useRunStream, type StreamMode } from '../api'
import { RunContext, type BriefDraft, type RunCtx } from '../state/context'
import { isResearchPhase } from '../state/reducer'
import { ResearchScreen } from './ResearchScreen'
import { BreederPanel } from '../components/BreederPanel'
import { AdModal } from '../components/AdModal'
import { WallScreen } from './WallScreen'
import { TreeScreen } from './TreeScreen'
import { IslandsScreen } from './IslandsScreen'
import { GraveyardScreen } from './GraveyardScreen'
import { FinalsScreen } from './FinalsScreen'
import { WinnerScreen } from './WinnerScreen'
import { GenebankScreen } from './GenebankScreen'
import { CrowdScreen } from './CrowdScreen'
import { ScriptsScreen } from './ScriptsScreen'
import { fmtUsd } from '../theme'
import { Finch } from '../components/dna'

const TABS: [string, string][] = [
  ['research', 'Research'],
  ['crowd', 'Crowd'],
  ['wall', 'Wall'],
  ['tree', 'Lineage'],
  ['islands', 'Islands'],
  ['graveyard', 'Graveyard'],
  ['genebank', 'Gene bank'],
  ['finals', 'Finals'],
  ['scripts', 'Scripts'],
]
export const FIXTURE_RUN_ID = 'run_fixture_demo'

export function RunScreen({ mode: baseMode }: { mode: 'live' | 'replay' | 'fixture' }) {
  const params = useParams()
  const [search, setSearch] = useSearchParams()
  const navigate = useNavigate()
  const location = useLocation()
  const fixtureFlag = search.get('fixture') === '1'
  const mode: StreamMode = fixtureFlag ? 'fixture' : baseMode
  const runId = mode === 'fixture' && !params.id ? FIXTURE_RUN_ID : params.id ?? FIXTURE_RUN_ID
  const speed = Number(search.get('speed') ?? (mode === 'live' ? 1 : 5)) || 5
  const basePath = baseMode === 'fixture' ? '/dev' : `/${baseMode === 'live' ? 'run' : 'replay'}/${runId}`

  const stream = useRunStream(runId, mode, speed)
  const [selectedAdId, setSelected] = useState<string | null>(null)
  const [modalId, setModalId] = useState<string | null>(null)
  const [briefDraft, setBriefDraft] = useState<BriefDraft>({})
  useEffect(() => setBriefDraft({}), [runId])
  // no explicit tab in the URL: the Research tab while research is running / at the research gate, else the Wall
  const tab = params.tab ?? (isResearchPhase(stream.state.status) ? 'research' : 'wall')
  // replays and finished (recorded) runs are immutable; the backend refuses changes with 409 too
  const readOnly = mode !== 'live' || stream.state.status === 'finished'

  const navigateToRun = useCallback((id: string) => navigate(`/run/${id}`), [navigate])
  const ctx: RunCtx = useMemo(
    () => ({
      runId,
      mode,
      readOnly,
      speed,
      state: stream.state,
      basePath,
      selectedAdId,
      selectAd: setSelected,
      openAd: setModalId,
      navigateToRun,
      briefDraft,
      setBriefDraft,
    }),
    [runId, mode, readOnly, speed, stream.state, basePath, selectedAdId, navigateToRun, briefDraft],
  )

  const setSpeed = (s: number) => {
    const n = new URLSearchParams(search)
    n.set('speed', String(s))
    setSearch(n)
  }
  const qs = location.search

  return (
    <RunContext.Provider value={ctx}>
      <div className="run-app">
        <header className="topbar">
          <div className="apphead">
            <Link to="/" className="brand">
              <Finch size={28} />
              <span>Darwin Studio</span>
            </Link>
            <nav className="tabs" aria-label="Run screens">
              <Link to="/new" className="tab-new">
                New brief
              </Link>
              {TABS.map(([k, label]) => (
                <NavLink key={k} to={`${basePath}/${k}${qs}`} className={() => (tab === k || (k === 'finals' && tab === 'winner') ? 'active' : '')}>
                  {label}
                </NavLink>
              ))}
            </nav>
            <div className="status">
              {mode === 'live' ? (
                <span className="live-badge" title={stream.error ?? ''}>
                  {stream.connected ? 'Live' : 'Reconnecting'}
                </span>
              ) : (
                <>
                  <span className="replay-badge">
                    {mode === 'fixture' ? 'Fixture' : 'Replay'} ×{speed}
                  </span>
                  {[1, 5, 20].map((s) => (
                    <button key={s} className={'sm ghost' + (s === speed ? ' on' : '')} onClick={() => setSpeed(s)}>
                      {s}×
                    </button>
                  ))}
                  <button className="sm ghost" onClick={stream.restart}>
                    Restart
                  </button>
                </>
              )}
            </div>
          </div>
          <div className="run" title={`${stream.state.brief.idea} — ${stream.state.brief.product}`}>
            {runId} · {stream.state.research && !stream.state.researchUi.briefDerived ? stream.state.brief.idea : stream.state.brief.product}
            {stream.state.brief.islands?.length ? ` · ${stream.state.brief.islands.join(' / ')}` : ''}
            {stream.state.current_generation >= 0 ? ` · gen ${stream.state.current_generation} (${stream.state.current_generation + 1} of ${stream.state.brief.generations})` : ''}
            {' · '}
            {fmtUsd(stream.state.cost_usd_total)} · seq {stream.state.lastSeq}
          </div>
        </header>
        <div className="run-body">
          <main className="run-main">
            {tab === 'research' && <ResearchScreen />}
            {tab === 'crowd' && <CrowdScreen />}
            {tab === 'wall' && <WallScreen />}
            {tab === 'tree' && <TreeScreen />}
            {tab === 'islands' && <IslandsScreen />}
            {tab === 'graveyard' && <GraveyardScreen />}
            {tab === 'finals' && <FinalsScreen />}
            {tab === 'winner' && <WinnerScreen />}
            {tab === 'scripts' && <ScriptsScreen />}
            {tab === 'genebank' && <GenebankScreen />}
          </main>
          <BreederPanel />
        </div>
        {modalId && <AdModal adId={modalId} onClose={() => setModalId(null)} />}
      </div>
    </RunContext.Provider>
  )
}
