import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, errText, type RunListItem } from '../api'
import { DEFAULT_BRIEF, DEFAULT_SETTINGS, type BreederSettings, type Brief, type JudgeSetting } from '../types'
import { HealthBadges, useHealth } from '../components/bits'
import { islandColor } from '../theme'
import { useAction } from '../components/useAction'

const ALL_ISLANDS = ['UK', 'Japan', 'US']

function productOf(r: RunListItem) {
  return r.product ?? r['brief.product'] ?? r.brief?.product ?? ''
}

export function BriefScreen() {
  const navigate = useNavigate()
  const { health, error: healthErr } = useHealth()
  const [brief, setBrief] = useState<Brief>(DEFAULT_BRIEF)
  const [settings, setSettings] = useState<BreederSettings>(DEFAULT_SETTINGS)
  const [defaultsNote, setDefaultsNote] = useState<string | null>(null)
  const [runs, setRuns] = useState<RunListItem[] | null>(null)
  const [runsErr, setRunsErr] = useState<string | null>(null)
  const act = useAction()

  useEffect(() => {
    api
      .defaults()
      .then((d) => {
        setBrief({ ...DEFAULT_BRIEF, ...d.brief })
        setSettings({ ...DEFAULT_SETTINGS, ...d.settings })
      })
      .catch(() => setDefaultsNote('Backend offline — using built-in defaults.'))
    api
      .listRuns()
      .then((r) => setRuns([...r].sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0))))
      .catch((e) => setRunsErr(errText(e)))
  }, [])

  const B = <K extends keyof Brief>(k: K, v: Brief[K]) => setBrief((b) => ({ ...b, [k]: v }))
  const S = <K extends keyof BreederSettings>(k: K, v: BreederSettings[K]) => setSettings((s) => ({ ...s, [k]: v }))
  const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean)

  const start = () =>
    act.run(async () => {
      const { run_id } = await api.createRun(brief, settings)
      await api.start(run_id)
      navigate(`/run/${run_id}`)
    })

  return (
    <div className="brief-page">
      <div className="row hero" style={{ alignItems: 'flex-end' }}>
        <div>
          <h1>Darwin Studio</h1>
          <div className="sub">We don't generate an ad. We breed one.</div>
        </div>
        <span className="spacer" />
        <HealthBadges health={health} error={healthErr} />
      </div>

      <div className="brief-grid">
        <div className="panel">
          <div className="row" style={{ marginBottom: '0.8rem' }}>
            <h2>The brief</h2>
            {defaultsNote && <span className="pill warn">{defaultsNote}</span>}
          </div>
          <div className="form-grid">
            <label className="field">
              Product
              <input value={brief.product} onChange={(e) => B('product', e.target.value)} />
            </label>
            <label className="field">
              Brand
              <input value={brief.brand} onChange={(e) => B('brand', e.target.value)} />
            </label>
            <label className="field full">
              Audience notes
              <textarea rows={2} value={brief.audience_notes} onChange={(e) => B('audience_notes', e.target.value)} />
            </label>
            <label className="field">
              Brand rules (one per line)
              <textarea rows={4} value={brief.brand_rules.join('\n')} onChange={(e) => B('brand_rules', lines(e.target.value))} />
            </label>
            <label className="field">
              Banned claims (one per line)
              <textarea rows={4} value={brief.banned_claims.join('\n')} onChange={(e) => B('banned_claims', lines(e.target.value))} />
            </label>
            <div className="field full">
              <span>Islands</span>
              <div className="row" style={{ gap: '1.2rem' }}>
                {ALL_ISLANDS.map((isl) => (
                  <label className="check" key={isl} style={{ color: islandColor(isl), fontWeight: 700, fontSize: '1.1rem' }}>
                    <input
                      type="checkbox"
                      checked={brief.islands.includes(isl)}
                      onChange={(e) =>
                        B('islands', e.target.checked ? ALL_ISLANDS.filter((i) => i === isl || brief.islands.includes(i)) : brief.islands.filter((i) => i !== isl))
                      }
                    />
                    {isl}
                  </label>
                ))}
              </div>
            </div>
            <label className="field">
              Population per island
              <input type="number" min={2} max={20} value={brief.population_per_island} onChange={(e) => B('population_per_island', Number(e.target.value))} />
            </label>
            <label className="field">
              Generations
              <input type="number" min={1} max={8} value={brief.generations} onChange={(e) => B('generations', Number(e.target.value))} />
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
              <input type="range" min={0} max={1} step={0.05} value={settings.selection_pressure} onChange={(e) => S('selection_pressure', Number(e.target.value))} />
            </label>
            <label className="check">
              <input type="checkbox" checked={settings.auto_approve} onChange={(e) => S('auto_approve', e.target.checked)} />
              Auto-approve generations (skip the human gate)
            </label>
            <label className="check">
              <input type="checkbox" checked={settings.render_survivors} onChange={(e) => S('render_survivors', e.target.checked)} />
              Render survivors with fal (costs money)
            </label>
          </div>
          <div className="row" style={{ marginTop: '1.2rem' }}>
            <button className="primary big" disabled={act.busy || brief.islands.length === 0} onClick={start}>
              {act.busy ? 'Starting…' : 'Start evolution'}
            </button>
            <span className="muted small">
              {brief.islands.length} islands × {brief.population_per_island} ads × {brief.generations} generations
            </span>
          </div>
          {act.error && <div className="error" style={{ marginTop: '0.6rem' }}>{act.error}</div>}
        </div>

        <div className="col">
          <div className="panel">
            <h2 style={{ marginBottom: '0.6rem' }}>Recorded runs</h2>
            {runsErr && <div className="faint small">Could not list runs ({runsErr}).</div>}
            {runs && runs.length === 0 && <div className="faint">No runs yet.</div>}
            <div className="col" style={{ gap: '0.4rem', maxHeight: '28rem', overflow: 'auto' }}>
              {runs?.map((r) => (
                <div key={r.id} className="row" style={{ borderBottom: '1px solid var(--line)', paddingBottom: '0.4rem' }}>
                  <div className="grow">
                    <div className="mono">{r.id}</div>
                    <div className="tiny muted">
                      {productOf(r)} · {r.status}
                      {r.created_at ? ` · ${new Date(r.created_at * 1000).toLocaleString()}` : ''}
                      {r.parent_run_id ? ` · fork of ${r.parent_run_id}` : ''}
                    </div>
                  </div>
                  <button className="sm" onClick={() => navigate(`/run/${r.id}`)}>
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
              <li>Ads are genomes of 8 text genes, bred on three islands.</li>
              <li>Predators (brand-safety + truth agents) kill bad ads before anyone sees them.</li>
              <li>A simulated crowd scores survivors — every score shows its source.</li>
              <li>You, the breeder, approve each generation: veto, rescue, lock genes, set pressure.</li>
              <li>Finalists meet real-person twins (brox) and this room's vote.</li>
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
