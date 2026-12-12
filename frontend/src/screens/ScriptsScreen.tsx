// Scripts tab (CONTRACT §13): the winning ad becomes 10 scripts for a 20 s video, each scored by the winner's
// island crowd (simulated digital twins) + Jev (AI judge); the best is auto-selected, a human can override,
// and an ElevenLabs voice is matched to the chosen script's voice spec.
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useRun } from '../state/context'
import type { LogLine, RunState } from '../state/reducer'
import { SOURCE_LABELS, emptyAdScripts, primaryFitness, type Ad, type AdScripts, type Asset, type ScriptScore, type VideoScript, type VoiceChoice, type VoiceSpec } from '../types'
import { fmtUsd, islandColor } from '../theme'
import { dot2 } from '../components/dna'
import { SourceBadge } from '../components/bits'
import { ENSEMBLE_LABEL, jevW, weightCaption } from '../components/jev'
import { useAction } from '../components/useAction'
import { HonestyLabel, VideoPlayer, scriptVideo } from '../components/WinnerVideo'
import './scripts.css'

const HONEST = 'Scripts by Claude · scored by simulated twins + Jev (AI) · voice by ElevenLabs'

/** The ad the scripts belong to: the winner, else the provisional leader (same rule as the Winner tab). */
function pickAd(state: RunState): { ad: Ad | undefined; provisional: boolean } {
  if (state.winnerId && state.ads[state.winnerId]) return { ad: state.ads[state.winnerId], provisional: false }
  const pool = (state.finals.finalist_ids.length ? state.finals.finalist_ids.map((id) => state.ads[id]) : Object.values(state.ads)).filter(
    (a) => a && (a.status === 'alive' || a.status === 'rescued'),
  )
  return { ad: pool.sort((a, b) => primaryFitness(b) - primaryFitness(a))[0], provisional: true }
}

const isScriptsLog = (l: LogLine) => !!l.scripts || /^scripts?\b/i.test(l.message)

/** ~seconds of speech: Japanese/Chinese by characters, everything else by words. */
export function voStats(text: string, lang: string): { n: number; unit: string; secs: number } {
  const cjk = /^(ja|zh|ko)/i.test(lang)
  if (cjk) {
    const n = text.replace(/[\s、。，．！？!?「」『』・]/g, '').length
    return { n, unit: 'characters', secs: n / 5.5 }
  }
  const n = text.trim() ? text.trim().split(/\s+/).length : 0
  return { n, unit: 'words', secs: n / 2.6 }
}

const AGE: Record<string, string> = { young: 'young', middle_aged: 'middle-aged', old: 'older' }

function rankScripts(x: AdScripts): VideoScript[] {
  return [...x.scripts].sort((a, b) => {
    const fa = x.scores[a.id]?.fitness
    const fb = x.scores[b.id]?.fitness
    if (fa == null && fb == null) return a.n - b.n
    if (fa == null) return 1
    if (fb == null) return -1
    return fb - fa
  })
}

export function ScriptsScreen() {
  const { state, runId, mode } = useRun()
  const { ad, provisional } = pickAd(state)
  const adId = ad && state.scripts[ad.id] ? ad.id : Object.keys(state.scripts)[0] ?? ad?.id ?? ''
  const forAd = state.ads[adId] ?? ad
  const x = state.scripts[adId] ?? emptyAdScripts()
  const ranked = useMemo(() => rankScripts(x), [x])
  const [open, setOpen] = useState<string | null>(null)
  const [requested, setRequested] = useState(false)
  const act = useAction()
  const canAct = mode === 'live'

  const logs = state.logs.filter(isScriptsLog)
  const last = logs[logs.length - 1]
  const step = last?.scripts?.step
  const scoredAll = x.scripts.length > 0 && x.scripts.every((s) => x.scores[s.id])
  const working = (requested || (!!last && step !== 'done' && step !== 'failed')) && !(scoredAll && x.selected && step === 'done')
  useEffect(() => {
    if (step === 'done' || step === 'failed') setRequested(false)
  }, [step])

  const shown = open && x.scripts.some((s) => s.id === open) ? open : x.selected ?? ranked[0]?.id ?? null
  const detail = x.scripts.find((s) => s.id === shown)

  if (!forAd) return <div className="empty">No winner yet. Scripts are written once a run has a winning ad.</div>
  const ic = islandColor(forAd.island)

  const write = (force = false) =>
    act.run(async () => {
      const r = await api.generateScripts(runId, { ad_id: forAd.id, n: 10, force: force || undefined })
      setRequested(true)
      return r
    }, 'scripts requested')

  return (
    <div className="scripts-screen" style={{ ['--ic' as string]: ic }}>
      <header className="scr-head">
        <div className="col" style={{ gap: '0.45rem', minWidth: 0 }}>
          <span className="mono-meta">
            {provisional ? 'Current leader (provisional)' : 'The winning ad'} · {forAd.species_name} · gen {forAd.generation} · 20-second video scripts
          </span>
          <h1 className="sentence">Ten ways to say it.</h1>
          <p className="scr-hl">“{forAd.headline}”</p>
          <div className="row wrap" style={{ gap: '0.5rem' }}>
            <span className="scr-isl">
              <span className="dot" style={{ background: ic }} />
              {forAd.island}
            </span>
            <span className="scr-lens">
              <b>Audience lens</b>
              {forAd.genome.audience_lens}
            </span>
            <span className="scr-lens">
              <b>Hook</b>
              {forAd.genome.hook}
            </span>
          </div>
        </div>
        <div className="scr-actions">
          {x.scripts.length === 0 ? (
            <button
              className="primary big"
              disabled={!canAct || act.busy || working}
              title={canAct ? 'Claude writes 10 scripts; the twins + Jev score them' : 'Replays and fixtures are read-only'}
              onClick={() => write()}
            >
              {working ? 'Writing…' : 'Write 10 scripts'}
            </button>
          ) : (
            canAct && (
              <button
                className="sm ghost"
                disabled={act.busy || working}
                onClick={() => window.confirm('Write 10 new scripts? The current ones stay in the event log.') && write(true)}
              >
                Rewrite all 10
              </button>
            )
          )}
          {!canAct && x.scripts.length === 0 && <span className="tiny faint">{mode === 'fixture' ? 'Fixture' : 'Replay'}: read-only</span>}
          {act.error && <span className="tiny scr-err">{act.error}</span>}
        </div>
      </header>

      {working && <Progress logs={logs} last={last} nScripts={x.scripts.length} nScored={Object.keys(x.scores).length} />}

      {x.scripts.length === 0 && !working && (
        <div className="scr-empty">
          <p className="serif">No scripts yet.</p>
          <p className="muted small">
            Claude writes ten different 20-second scripts from the winning genome: scenes, on-screen text, a voice-over in the {forAd.island} market's
            language and a voice brief. The {forAd.island} twins and Jev score each one; the best is chosen and given an ElevenLabs voice.
          </p>
        </div>
      )}

      {x.scripts.length > 0 && (
        <>
          <ChosenBanner x={x} />
          <div className="scr-body">
            <div className="scr-grid">
              {ranked.map((s, i) => (
                <ScriptCard key={s.id} s={s} rank={x.scores[s.id] ? i + 1 : null} x={x} active={s.id === shown} onOpen={() => setOpen(s.id)} />
              ))}
            </div>
            {detail && <ScriptDetail key={detail.id} s={detail} x={x} adId={adId} canAct={canAct} />}
          </div>
        </>
      )}

      <footer className="scr-foot">
        <span className="sim-tag">AI</span>
        <span className="sim-tag">SIM</span>
        {HONEST}
      </footer>
    </div>
  )
}

function Progress({ logs, last, nScripts, nScored }: { logs: LogLine[]; last?: LogLine; nScripts: number; nScored: number }) {
  const total = last?.scripts?.total ?? 10
  const step = last?.scripts?.step ?? (nScripts ? (nScored < nScripts ? 'scoring' : 'voice') : 'writing')
  const steps = ['writing', 'scoring', 'voice']
  const idx = Math.max(0, steps.indexOf(step))
  const frac = nScripts ? (idx + (step === 'scoring' ? nScored / Math.max(1, nScripts) : 0.5)) / steps.length : 0.08
  return (
    <div className="scr-progress" role="status">
      <div className="row" style={{ gap: '1rem' }}>
        <span className="caps">{step === 'writing' ? `Claude is writing ${total} scripts…` : step === 'scoring' ? `The twins + Jev are scoring (${nScored}/${nScripts})…` : 'Matching a voice…'}</span>
        <span className="spacer" />
        <span className="mono-meta">{steps.map((s, i) => (i <= idx ? `● ${s}` : `○ ${s}`)).join('   ')}</span>
      </div>
      <div className="vid-progress scr-bar">
        <span style={{ width: `${Math.round(Math.min(1, frac) * 100)}%` }} />
      </div>
      <ul className="tiny faint vid-steps">
        {logs.slice(-4).map((l) => (
          <li key={l.seq} className={l.level === 'warn' ? 'warn' : undefined}>
            {l.message.replace(/^scripts?:\s*/i, '')}
          </li>
        ))}
      </ul>
    </div>
  )
}

function ChosenBanner({ x }: { x: AdScripts }) {
  const s = x.scripts.find((sc) => sc.id === x.selected)
  if (!s) return null
  const sc = x.scores[s.id]
  const v = x.voice[s.id]
  return (
    <div className="scr-chosen">
      <span className={'scr-by ' + (x.selected_by === 'human' ? 'human' : '')}>{x.selected_by === 'human' ? 'Chosen by you' : 'Chosen by crowd + Jev'}</span>
      <span className="serif scr-chosen-t">{s.title}</span>
      {sc && (
        <span className="mono-meta">
          fitness {dot2(sc.fitness)} · crowd {dot2(sc.crowd)} · Jev {(sc.jev * 10).toFixed(1)}
        </span>
      )}
      {v && <span className="mono-meta">· voice: {v.name}</span>}
      {x.selected_by === 'human' && x.selected_reason && <span className="tiny muted">“{x.selected_reason}”</span>}
    </div>
  )
}

function ScoreBlock({ sc, wide = false }: { sc?: ScriptScore; wide?: boolean }) {
  if (!sc)
    return (
      <div className="scr-score pending">
        <div className="scr-fit">
          <i />
        </div>
        <span className="tiny faint">being scored by the twins + Jev…</span>
      </div>
    )
  return (
    <div className={'scr-score' + (wide ? ' wide' : '')}>
      <div className="scr-fit" title={`${ENSEMBLE_LABEL}: (1−w)·crowd + w·Jev`}>
        <i style={{ width: `${Math.round(sc.fitness * 100)}%` }} />
        <span className="crowd-tick" style={{ left: `${Math.round(sc.crowd * 100)}%` }} title={`crowd ${dot2(sc.crowd)}`} />
        <span className="jev-tick" style={{ left: `${Math.round(sc.jev * 100)}%` }} title={`Jev ${(sc.jev * 10).toFixed(1)}`} />
      </div>
      <div className="scoreline">
        {'crowd '}
        {dot2(sc.crowd)}
        {' · '}
        <span className="jv">Jev&nbsp;{(sc.jev * 10).toFixed(1)}</span>
        {' · fitness '}
        <b>{dot2(sc.fitness)}</b>
        {sc.stops != null && <span className="faint">{` · ${sc.stops} stops`}</span>}
        {sc.likes != null && <span className="faint">{` · ${sc.likes} likes`}</span>}
      </div>
      <div className="row wrap scr-badges">
        <SourceBadge kind="local_crowd" label={`crowd · ${sc.island ? sc.island + ' twins' : 'digital twins'}`} simulated />
        <SourceBadge kind="jev" label="Jev = AI judge" simulated />
      </div>
    </div>
  )
}

function VoiceChips({ v }: { v: VoiceSpec }) {
  return (
    <div className="scr-chips" title={v.notes || undefined}>
      <span className="vchip">{v.gender}</span>
      <span className="vchip">{AGE[v.age] ?? v.age}</span>
      <span className="vchip">{v.accent}</span>
      <span className="vchip d">{v.delivery}</span>
      <span className="vchip">{v.pace} pace</span>
      <span className="vchip en" title={`energy ${v.energy}/5`}>
        energy{' '}
        {[1, 2, 3, 4, 5].map((i) => (
          <i key={i} className={i <= v.energy ? 'on' : ''} />
        ))}
      </span>
    </div>
  )
}

function ScriptCard({ s, rank, x, active, onOpen }: { s: VideoScript; rank: number | null; x: AdScripts; active: boolean; onOpen: () => void }) {
  const sc = x.scores[s.id]
  const chosen = x.selected === s.id
  return (
    <button className={'scr-card' + (chosen ? ' chosen' : '') + (active ? ' active' : '')} onClick={onOpen} aria-pressed={active}>
      <div className="row" style={{ gap: '0.5rem', width: '100%' }}>
        <span className="scr-rank">{rank ? `#${rank}` : '—'}</span>
        <span className="mono-meta">script {String(s.n).padStart(2, '0')}</span>
        <span className="spacer" />
        {chosen && <span className={'scr-by sm ' + (x.selected_by === 'human' ? 'human' : '')}>{x.selected_by === 'human' ? 'Chosen by you' : 'Chosen by crowd + Jev'}</span>}
      </div>
      <h3 className="scr-title">{s.title}</h3>
      <p className="scr-concept">{s.concept}</p>
      <div className="scr-target">
        <b>for</b> {s.target}
      </div>
      <ScoreBlock sc={sc} />
      <VoiceChips v={s.voice_spec} />
      <div className="scr-music">♪ {s.music_mood}</div>
      {sc?.top_quotes?.length ? (
        <div className="scr-quotes">
          {sc.top_quotes.slice(0, 2).map((q, i) => (
            <q key={i}>{q}</q>
          ))}
        </div>
      ) : null}
    </button>
  )
}

function Timeline({ s, hover, setHover }: { s: VideoScript; hover: number | null; setHover: (i: number | null) => void }) {
  const dur = s.duration_s || Math.max(20, ...s.scenes.map((c) => c.end_s))
  const ticks = Array.from({ length: Math.floor(dur / 5) + 1 }, (_, i) => i * 5)
  return (
    <div className="scr-tl">
      <div className="scr-tl-bar">
        {s.scenes.map((c, i) => (
          <div
            key={c.idx}
            className={'scr-tl-blk' + (hover === i ? ' on' : '')}
            style={{ left: `${(c.start_s / dur) * 100}%`, width: `${((c.end_s - c.start_s) / dur) * 100}%` }}
            onMouseEnter={() => setHover(i)}
            onMouseLeave={() => setHover(null)}
            title={`${c.start_s}–${c.end_s} s · ${c.shot}`}
          >
            <b>{i + 1}</b>
            {c.on_screen_text && <span>{c.on_screen_text}</span>}
          </div>
        ))}
      </div>
      <div className="scr-tl-ticks">
        {ticks.map((t) => (
          <span key={t} style={{ left: `${(t / dur) * 100}%` }}>
            {t}s
          </span>
        ))}
      </div>
      <ol className="scr-scenes">
        {s.scenes.map((c, i) => (
          <li key={c.idx} className={hover === i ? 'on' : ''} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
            <span className="t">
              <b>{i + 1}</b>
              {fmtS(c.start_s)}–{fmtS(c.end_s)} s
            </span>
            <span className="shot">{c.shot}</span>
            <span className="cam">{c.camera}</span>
            {c.on_screen_text ? <span className="ost">“{c.on_screen_text}”</span> : <span className="ost none">no on-screen text</span>}
          </li>
        ))}
      </ol>
    </div>
  )
}

const fmtS = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1))

function labelList(l: unknown): string[] {
  if (Array.isArray(l)) return l.map(String)
  if (l && typeof l === 'object') return Object.values(l as Record<string, unknown>).filter((v) => v != null && v !== '').map((v) => String(v).replace(/_/g, ' '))
  return []
}

function VoicePanel({ v, vo, chosen }: { v?: VoiceChoice; vo?: Asset; chosen: boolean }) {
  // the rendered voice-over first; if it cannot load, the library preview; else an honest note
  const sources = [vo?.url && { url: vo.url, kind: 'vo' as const }, v?.preview_url && { url: v.preview_url, kind: 'preview' as const }].filter(Boolean) as {
    url: string
    kind: 'vo' | 'preview'
  }[]
  const [failed, setFailed] = useState(0)
  const src = sources[failed]
  if (!v)
    return (
      <div className="scr-voice none">
        <h4>The voice</h4>
        <p className="small muted" style={{ margin: 0 }}>
          {chosen
            ? 'Matching an ElevenLabs voice to this brief…'
            : 'A voice is matched only for the chosen script. Choose this script to match one and render its voice-over.'}
        </p>
      </div>
    )
  const others = v.candidates.filter((c) => c.voice_id !== v.voice_id)
  return (
    <div className="scr-voice">
      <div className="row" style={{ alignItems: 'flex-start', gap: '1rem' }}>
        <div className="col" style={{ gap: '0.3rem', minWidth: 0, flex: 1 }}>
          <span className="caps">Matched voice · {v.provider === 'none' ? 'no provider' : 'ElevenLabs'}</span>
          <h4>{v.name}</h4>
          <div className="scr-chips">
            {[v.gender, AGE[v.age] ?? v.age, v.accent, v.descriptive, v.use_case?.replace(/_/g, ' '), v.language]
              .filter(Boolean)
              .map((t, i) => (
                <span key={i} className="vchip">
                  {t}
                </span>
              ))}
          </div>
        </div>
        <div className="scr-match">
          <b>{Math.round(v.match_score * 100)}</b>
          <span>% match</span>
        </div>
      </div>
      {v.why && <p className="scr-why">{v.why}</p>}
      {src ? (
        <div className="col" style={{ gap: '0.25rem' }}>
          <audio key={src.url} controls preload="metadata" src={src.url} onError={() => setFailed((f) => f + 1)} />
          <span className="tiny faint">
            {src.kind === 'vo'
              ? `This script's voice-over · ${vo?.model ?? 'elevenlabs'}${vo?.cost_usd ? ` · ${fmtUsd(vo.cost_usd)}` : ''}`
              : 'Library preview of this voice (not this script)'}
          </span>
        </div>
      ) : (
        <span className="tiny faint">{sources.length ? 'Audio could not be loaded here.' : 'No audio yet: the voice-over has not been rendered.'}</span>
      )}
      {others.length > 0 && (
        <div className="scr-cands">
          <span className="caps">Other candidates</span>
          {others.slice(0, 4).map((c) => (
            <div key={c.voice_id} className="scr-cand">
              <span className="nm">{c.name}</span>
              <span className="lb">{labelList(c.labels).join(' · ')}</span>
              <span className="scr-mini">
                <i style={{ width: `${Math.round(c.match_score * 100)}%` }} />
              </span>
              <span className="n">{Math.round(c.match_score * 100)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function ScriptDetail({ s, x, adId, canAct }: { s: VideoScript; x: AdScripts; adId: string; canAct: boolean }) {
  const { state, runId } = useRun()
  const [hover, setHover] = useState<number | null>(null)
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  const act = useAction()
  const sc = x.scores[s.id]
  const chosen = x.selected === s.id
  const st = voStats(s.voiceover.text, s.voiceover.language)
  const dur = s.duration_s || 20
  const over = st.secs > dur
  return (
    <aside className={'scr-detail' + (chosen ? ' chosen' : '')}>
      <div className="row" style={{ gap: '0.5rem' }}>
        <span className="mono-meta">
          script {String(s.n).padStart(2, '0')} · {s.id} · {s.created_by}
        </span>
        <span className="spacer" />
        {chosen && <span className={'scr-by sm ' + (x.selected_by === 'human' ? 'human' : '')}>{x.selected_by === 'human' ? 'Chosen by you' : 'Chosen by crowd + Jev'}</span>}
      </div>
      <h2 className="scr-d-title">{s.title}</h2>
      <p className="scr-d-concept">{s.concept}</p>
      <p className="small muted" style={{ margin: 0 }}>
        <b className="ink">Why it fits {s.target.toLowerCase()}:</b> {s.rationale}
      </p>

      <section>
        <div className="scr-sec-h">
          <h4>Scenes</h4>
          <span className="mono-meta">
            {s.scenes.length} shots · {dur} s
          </span>
        </div>
        <Timeline s={s} hover={hover} setHover={setHover} />
      </section>

      <section>
        <div className="scr-sec-h">
          <h4>Voice-over</h4>
          <span className={'mono-meta' + (over ? ' warn' : '')}>
            {st.n} {st.unit} · ~{Math.round(st.secs)} s of {dur} s · {s.voiceover.language}
          </span>
        </div>
        <blockquote className="scr-vo" lang={s.voiceover.language}>
          {s.voiceover.text}
        </blockquote>
        <div className="scr-vo-fill" title="spoken length vs the 20 s ad">
          <i className={over ? 'over' : ''} style={{ width: `${Math.min(100, Math.round((st.secs / dur) * 100))}%` }} />
        </div>
        <div className="row wrap" style={{ gap: '0.5rem', marginTop: '0.6rem' }}>
          <span className="caps">Voice brief</span>
          <VoiceChips v={s.voice_spec} />
        </div>
        {s.voice_spec.notes && <p className="tiny muted" style={{ margin: '0.3rem 0 0' }}>{s.voice_spec.notes}</p>}
        <div className="scr-music" style={{ marginTop: '0.4rem' }}>
          ♪ {s.music_mood}
        </div>
      </section>

      <VoicePanel key={s.id} v={x.voice[s.id]} vo={x.voiceovers[s.id]} chosen={chosen} />

      <section>
        <div className="scr-sec-h">
          <h4>What the judges said</h4>
          <span className="tiny faint">{weightCaption(jevW(state))}</span>
        </div>
        <ScoreBlock sc={sc} wide />
        {sc && (
          <div className="scr-legend">
            <span><i className="f" />fitness ({ENSEMBLE_LABEL.toLowerCase()})</span>
            <span><i className="c" />crowd</span>
            <span><i className="j" />Jev</span>
          </div>
        )}
        {sc?.top_quotes?.length ? (
          <div className="scr-quotes big">
            {sc.top_quotes.slice(0, 3).map((q, i) => (
              <q key={i}>{q}</q>
            ))}
            <span className="tiny faint">
              <span className="sim-tag">SIM</span>
              {SOURCE_LABELS.local_crowd}, {sc.island} — not real people
            </span>
          </div>
        ) : null}
      </section>

      {chosen && <ScriptVideo s={s} adId={adId} canAct={canAct} />}

      <div className="scr-use">
        {chosen ? (
          <span className="small muted">
            {x.selected_by === 'human' ? 'You chose this script' : 'The crowd and Jev chose this script'}
            {x.selected_reason ? ` — “${x.selected_reason}”` : ''}. It feeds the voice-over{x.voiceovers[s.id] ? ' (rendered)' : ''}.
          </span>
        ) : asking ? (
          <div className="col" style={{ gap: '0.5rem', width: '100%' }}>
            <label className="caps" htmlFor="scr-reason">
              Why this one? (optional, kept in the log)
            </label>
            <input id="scr-reason" value={reason} placeholder="e.g. calmer voice suits the 7 a.m. moment" onChange={(e) => setReason(e.target.value)} autoFocus />
            <div className="row" style={{ gap: '0.5rem' }}>
              <button
                className="primary"
                disabled={act.busy}
                onClick={() =>
                  act.run(async () => {
                    const r = await api.selectScript(runId, { ad_id: adId, script_id: s.id, reason: reason.trim() })
                    setAsking(false)
                    return r
                  }, 'script chosen')
                }
              >
                {act.busy ? 'Choosing…' : 'Use this script'}
              </button>
              <button className="ghost" onClick={() => setAsking(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <button className="primary" disabled={!canAct} title={canAct ? 'Override the crowd + Jev choice' : 'Read-only (replay / fixture)'} onClick={() => setAsking(true)}>
            Use this script
          </button>
        )}
        {!chosen && !asking && <span className="tiny faint">Overrides the crowd + Jev pick; the voice is re-matched and re-rendered.</span>}
        {act.error && <span className="tiny scr-err">{act.error}</span>}
      </div>
    </aside>
  )
}

/** The selected script's 20 s video: a mini player if it exists, else (live only) a button to make it. */
function ScriptVideo({ s, adId, canAct }: { s: VideoScript; adId: string; canAct: boolean }) {
  const { state, runId } = useRun()
  const act = useAction()
  const [requested, setRequested] = useState(false)
  const video = scriptVideo(state.ads[adId], s.id)
  const lines = state.logs.filter((l) => l.message.startsWith('Winner video:') && l.winner_video?.script_id === s.id)
  const last = lines[lines.length - 1]
  const step = last?.winner_video?.step
  const rendering = !video && (requested || (!!last && step !== 'failed' && step !== 'done'))
  useEffect(() => {
    if (video || step === 'failed') setRequested(false)
  }, [video, step])
  if (!video && !canAct && !last) return null
  return (
    <section>
      <div className="scr-sec-h">
        <h4>The 20 s video</h4>
        <span className="mono-meta">{s.scenes.length} scenes · this script's voice-over</span>
      </div>
      {video ? (
        <>
          <VideoPlayer asset={video} compact />
          <HonestyLabel asset={video} />
        </>
      ) : rendering ? (
        <div className="small muted">Rendering with fal… {last ? last.message.slice('Winner video:'.length).trim() : 'starting…'}</div>
      ) : (
        <div className="row wrap" style={{ gap: '0.5rem', alignItems: 'center' }}>
          <button
            className="primary"
            disabled={!canAct || act.busy}
            onClick={() =>
              act.run(async () => {
                const go = async (confirm?: boolean) => {
                  const r = await api.winnerVideo(runId, { ad_id: adId, use_script: true, confirm_over_budget: confirm })
                  setRequested(!r.cached)
                  return r
                }
                try {
                  return await go()
                } catch (e) {
                  const body = (e as { body?: { needs_confirmation?: boolean; estimated_usd?: number } }).body
                  if (body?.needs_confirmation && window.confirm(`Estimated ${fmtUsd(body.estimated_usd ?? 0)} — over budget. Render anyway?`))
                    return await go(true)
                  throw e
                }
              }, 'video requested')
            }
          >
            Make the 20 s video from this script
          </button>
          {step === 'failed' && last && <span className="tiny scr-err">{last.message.slice('Winner video:'.length).trim()}</span>}
          {act.error && <span className="tiny scr-err">{act.error}</span>}
        </div>
      )}
    </section>
  )
}
