import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, autoResearchProvider, errText, type RunListItem } from '../api'
import {
  DEFAULT_BRIEF,
  DEFAULT_IDEA,
  DEFAULT_SETTINGS,
  RESEARCH_PROVIDER_LABELS,
  type BreederSettings,
  type JudgeSetting,
  type ResearchSetting,
} from '../types'
import { HealthBadges, useHealth } from '../components/bits'
import { islandColor } from '../theme'
import { useAction } from '../components/useAction'
import { Finch } from '../components/dna'

const ALL_ISLANDS = ['UK', 'Japan', 'US']

const EXAMPLES = [
  'A London specialty café launching a winter drink',
  'An indie bike shop selling e-cargo bikes to young families',
  'A refillable deodorant from a two-person startup',
  'A late-night ramen bar opening a second location',
  'A language-learning app for grandparents',
]

function titleOf(r: RunListItem & { idea?: string; 'brief.idea'?: string }) {
  return r.idea ?? r['brief.idea'] ?? r.product ?? r['brief.product'] ?? r.brief?.product ?? ''
}

export function BriefScreen() {
  const navigate = useNavigate()
  const { health, error: healthErr } = useHealth()
  const [idea, setIdea] = useState('')
  const [placeholder, setPlaceholder] = useState(DEFAULT_IDEA)
  const [islands, setIslands] = useState<string[]>(DEFAULT_BRIEF.islands)
  const [pop, setPop] = useState(DEFAULT_BRIEF.population_per_island)
  const [gens, setGens] = useState(DEFAULT_BRIEF.generations)
  const [settings, setSettings] = useState<BreederSettings>(DEFAULT_SETTINGS)
  const [advanced, setAdvanced] = useState(false)
  const [defaultsNote, setDefaultsNote] = useState<string | null>(null)
  const [runs, setRuns] = useState<RunListItem[] | null>(null)
  const [runsErr, setRunsErr] = useState<string | null>(null)
  const act = useAction()

  useEffect(() => {
    api
      .defaults()
      .then((d) => {
        if (d.brief?.idea) setPlaceholder(d.brief.idea)
        if (d.brief?.islands?.length) setIslands(d.brief.islands)
        if (d.brief?.population_per_island) setPop(d.brief.population_per_island)
        if (d.brief?.generations) setGens(d.brief.generations)
        setSettings({ ...DEFAULT_SETTINGS, ...d.settings })
      })
      .catch(() => setDefaultsNote('Backend offline — using built-in defaults.'))
    api
      .listRuns()
      .then((r) => setRuns([...r].sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0))))
      .catch((e) => setRunsErr(errText(e)))
  }, [])

  const S = <K extends keyof BreederSettings>(k: K, v: BreederSettings[K]) => setSettings((s) => ({ ...s, [k]: v }))
  const theIdea = idea.trim() || placeholder
  const autoProv = autoResearchProvider(health)
  const effective = settings.research === 'auto' ? autoProv : settings.research

  const start = () =>
    act.run(async () => {
      const { run_id } = await api.createRun(
        { idea: theIdea, islands, population_per_island: pop, generations: gens },
        settings,
      )
      await api.start(run_id)
      navigate(`/run/${run_id}`)
    })

  return (
    <div className="brief-page">
      <header className="brief-nav">
        <Link to="/" className="brand">
          <Finch size={28} />
          <span>Darwin Studio</span>
        </Link>
        <nav aria-label="Main">
          <Link to="/">Home</Link>
          <a href="#runs">Recorded runs</a>
          <Link to="/dev">Offline demo</Link>
        </nav>
        <HealthBadges health={health} error={healthErr} />
      </header>
      <div className="hero">
        <div className="mono-meta">New brief · one idea in, one ad out</div>
        <h1>We don't generate an ad. We breed one.</h1>
      </div>

      <div className="brief-grid">
        <div className="col" style={{ gap: '1rem' }}>
          <div className="panel idea-panel">
            <div className="row" style={{ marginBottom: '0.6rem' }}>
              <h2 className="idea-q">What do you want to launch?</h2>
              <span className="spacer" />
              {defaultsNote && <span className="pill warn">{defaultsNote}</span>}
            </div>
            <textarea
              className="idea-input"
              rows={3}
              autoFocus
              placeholder={placeholder}
              value={idea}
              onChange={(e) => setIdea(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !act.busy && islands.length) start()
              }}
            />
            <div className="row wrap" style={{ marginTop: '0.6rem', gap: '0.4rem' }}>
              <span className="mono-meta">try</span>
              {EXAMPLES.map((x) => (
                <button key={x} className="sm chip" onClick={() => setIdea(x)}>
                  {x}
                </button>
              ))}
            </div>
            <div className="idea-explain small muted">
              That's all you write. Research agents search the web per market — demographics, competitors and their ad
              angles, seasonal moments, culture, channels, ad regulation — store it in the gene bank, and derive the brief.
              You review it at the <b>research gate</b>, then gen 0 is bred from it.
            </div>
            <div className="row" style={{ marginTop: '1rem' }}>
              <button className="primary big breed-btn" disabled={act.busy || islands.length === 0} onClick={start}>
                {act.busy ? 'Starting…' : 'Start run'}
              </button>
              <span className="muted small">
                {islands.length} islands × {pop} ads × {gens} generations
                {effective && (
                  <>
                    {' '}· research: <ProviderText provider={effective} />
                  </>
                )}
              </span>
            </div>
            {act.error && <div className="error" style={{ marginTop: '0.6rem' }}>{act.error}</div>}
          </div>

          <div className="panel">
            <button className="ghost adv-toggle" onClick={() => setAdvanced((a) => !a)}>
              {advanced ? '▾' : '▸'} Advanced
              <span className="faint small"> — islands, population, gates, judge, research provider</span>
            </button>
            {advanced && (
              <div className="form-grid" style={{ marginTop: '0.8rem' }}>
                <div className="field full">
                  <span>Islands (markets)</span>
                  <div className="row" style={{ gap: '1.2rem' }}>
                    {ALL_ISLANDS.map((isl) => (
                      <label className="check" key={isl} style={{ fontWeight: 600, fontSize: '1rem' }}>
                        <span className="dot" style={{ background: islandColor(isl) }} />
                        <input
                          type="checkbox"
                          checked={islands.includes(isl)}
                          onChange={(e) =>
                            setIslands(
                              e.target.checked
                                ? ALL_ISLANDS.filter((i) => i === isl || islands.includes(i))
                                : islands.filter((i) => i !== isl),
                            )
                          }
                        />
                        {isl}
                      </label>
                    ))}
                  </div>
                </div>
                <label className="field">
                  Population per island
                  <input type="number" min={2} max={30} value={pop} onChange={(e) => setPop(Number(e.target.value))} />
                </label>
                <label className="field">
                  Generations
                  <input type="number" min={1} max={20} value={gens} onChange={(e) => setGens(Number(e.target.value))} />
                </label>
                <label className="field">
                  Research provider
                  <select value={settings.research} onChange={(e) => S('research', e.target.value as ResearchSetting)}>
                    <option value="auto">auto — {autoProv ? RESEARCH_PROVIDER_LABELS[autoProv] : 'best available'}</option>
                    <option value="firecrawl">{RESEARCH_PROVIDER_LABELS.firecrawl}</option>
                    <option value="claude_web_search">{RESEARCH_PROVIDER_LABELS.claude_web_search}</option>
                    <option value="model_knowledge">{RESEARCH_PROVIDER_LABELS.model_knowledge}</option>
                    <option value="synthetic">{RESEARCH_PROVIDER_LABELS.synthetic}</option>
                  </select>
                </label>
                <label className="field">
                  Research queries per island
                  <input
                    type="number"
                    min={1}
                    max={12}
                    value={settings.research_queries_per_island}
                    onChange={(e) => S('research_queries_per_island', Number(e.target.value))}
                  />
                </label>
                <label className="field">
                  Judge
                  <select value={settings.judge} onChange={(e) => S('judge', e.target.value as JudgeSetting)}>
                    <option value="auto">auto — MiroFish, fall back to LLM panel</option>
                    <option value="mirofish">MiroFish (simulated crowd)</option>
                    <option value="local_crowd">LLM persona panel (simulated)</option>
                  </select>
                </label>
                <label className="field">
                  Selection pressure ({settings.selection_pressure.toFixed(2)})
                  <input
                    type="range"
                    min={0}
                    max={1}
                    step={0.05}
                    value={settings.selection_pressure}
                    onChange={(e) => S('selection_pressure', Number(e.target.value))}
                  />
                </label>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={settings.auto_approve_research}
                    onChange={(e) => S('auto_approve_research', e.target.checked)}
                  />
                  Auto-approve research (skip the research gate)
                </label>
                <label className="check">
                  <input type="checkbox" checked={settings.auto_approve} onChange={(e) => S('auto_approve', e.target.checked)} />
                  Auto-approve generations (skip the breeder gate)
                </label>
                <label className="check">
                  <input type="checkbox" checked={!!settings.auto_finish} onChange={(e) => S('auto_finish', e.target.checked)} />
                  Auto-finish (finals, winner by crowd + Jev, then 10 scripts, voice and the 20 s video)
                </label>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={settings.render_survivors}
                    onChange={(e) => S('render_survivors', e.target.checked)}
                  />
                  Render survivors with fal (costs money)
                </label>
              </div>
            )}
          </div>
        </div>

        <div className="col">
          <div className="panel">
            <h2 id="runs" style={{ marginBottom: '0.8rem' }}>Recorded runs</h2>
            {runsErr && <div className="faint small">Could not list runs ({runsErr}).</div>}
            {runs && runs.length === 0 && <div className="faint">No runs yet.</div>}
            <div className="col" style={{ gap: '0.4rem', maxHeight: '28rem', overflow: 'auto' }}>
              {runs?.map((r) => (
                <div key={r.id} className="row" style={{ borderBottom: '1px solid var(--line)', paddingBottom: '0.4rem' }}>
                  <div className="grow">
                    <div className="mono" style={{ color: 'var(--ink)' }}>{r.id}</div>
                    <div className="tiny muted">
                      {titleOf(r)} · {r.status}
                      {r.created_at ? ` · ${new Date(r.created_at * 1000).toLocaleString()}` : ''}
                      {r.parent_run_id ? ` · fork of ${r.parent_run_id}` : ''}
                    </div>
                  </div>
                  <button className="sm ghost" onClick={() => navigate(`/run/${r.id}`)}>
                    Open
                  </button>
                  {r.recorded !== false && (
                    <button className="sm" onClick={() => navigate(`/replay/${r.id}?speed=5`)}>
                      Replay
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>
          <div className="panel small">
            <h3 style={{ marginBottom: '0.4rem' }}>How it works</h3>
            <ol style={{ margin: 0, paddingLeft: '1.2rem' }} className="col">
              <li>You give an idea. Research agents study each market on the web and store it in the gene bank.</li>
              <li>You review the research and the derived brief, strike anything wrong, approve.</li>
              <li>Ads are genomes of 8 text genes, bred on three islands — each one cites the findings that inspired it.</li>
              <li>Predators (brand-safety + truth agents) kill bad ads; a simulated crowd scores survivors.</li>
              <li>You, the breeder, approve each generation; finalists meet brox twins and this room's vote.</li>
            </ol>
            <div style={{ marginTop: '0.6rem' }}>
              <Link to="/dev">Offline demo (synthetic fixture log) →</Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function ProviderText({ provider }: { provider: string }) {
  const cls = provider === 'model_knowledge' ? 'prov-unsourced' : provider === 'synthetic' ? 'prov-synthetic' : 'prov-sourced'
  return <span className={cls}>{RESEARCH_PROVIDER_LABELS[provider] ?? provider}</span>
}
