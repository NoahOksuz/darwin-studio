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
import { fmtUsd } from '../theme'

const TABS: [string, string][] = [
  ['research', 'Research'],
  ['wall', 'Wall'],
  ['tree', 'Family tree'],
  ['islands', 'Islands'],
  ['graveyard', 'Graveyard'],
  ['finals', 'Finals'],
  ['winner', 'Winner'],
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
          <Link to="/" className="brand" style={{ textDecoration: 'none' }}>
            <span className="name">Darwin Studio</span>
            <span className="tag">We don't generate an ad. We breed one.</span>
          </Link>
          <nav className="tabs">
            {TABS.map(([k, label]) => (
              <NavLink key={k} to={`${basePath}/${k}${qs}`} className={() => (tab === k ? 'active' : '')}>
                {label}
              </NavLink>
            ))}
          </nav>
          <span className="spacer" />
          <div className="col topbar-meta" style={{ gap: 0, alignItems: 'flex-end', minWidth: 0 }}>
            <span className="small muted topbar-title" title={`${stream.state.brief.idea} — ${stream.state.brief.product}`}>
              {stream.state.research && !stream.state.researchUi.briefDerived ? stream.state.brief.idea : stream.state.brief.product}
            </span>
            <span className="tiny faint mono">
              {runId} · seq {stream.state.lastSeq} · {fmtUsd(stream.state.cost_usd_total)}
            </span>
          </div>
          {mode === 'live' ? (
            <span className="live-badge" title={stream.error ?? ''}>
              {stream.connected ? 'LIVE' : 'RECONNECTING'}
            </span>
          ) : (
            <div className="row">
              <span className="replay-badge">
                {mode === 'fixture' ? 'FIXTURE' : 'REPLAY'} ×{speed}
              </span>
              {[1, 5, 20].map((s) => (
                <button key={s} className={'sm' + (s === speed ? ' primary' : '')} onClick={() => setSpeed(s)}>
                  {s}×
                </button>
              ))}
              <button className="sm" onClick={stream.restart}>
                Restart
              </button>
            </div>
          )}
        </header>
        <div className="run-body">
          <main className="run-main">
            {tab === 'research' && <ResearchScreen />}
            {tab === 'wall' && <WallScreen />}
            {tab === 'tree' && <TreeScreen />}
            {tab === 'islands' && <IslandsScreen />}
            {tab === 'graveyard' && <GraveyardScreen />}
            {tab === 'finals' && <FinalsScreen />}
            {tab === 'winner' && <WinnerScreen />}
          </main>
          <BreederPanel />
        </div>
        {modalId && <AdModal adId={modalId} onClose={() => setModalId(null)} />}
      </div>
    </RunContext.Provider>
  )
}
