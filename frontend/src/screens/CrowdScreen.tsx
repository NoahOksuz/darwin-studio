// Crowd tab (CONTRACT §10): the run's persistent crowd twins — simulated people stored as Twin nodes
// in TuringDB and reused across runs. NEVER real people; the honesty label stays visible.
// Shown as one "room" of stick figures grouped by market; hover a figure for its card, click to pin.
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useRun } from '../state/context'
import { islandsOf } from '../state/reducer'
import type { Twin } from '../types'
import { ISLAND_SUBTITLE, islandColor } from '../theme'
import { dot2, numberWord } from '../components/dna'
import './crowd.css'

const HONEST = 'Simulated digital twins — synthesised by AI from web research, stored as nodes in TuringDB. Not real people.'

const reused = (t: Twin, runId: string) => t.runs_seen > 1 || (!!t.created_run_id && t.created_run_id !== runId)

function hash(s: string) {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619)
  return h >>> 0
}

const FEMALE = /\b(she|her|woman|female|mother|mum|mom|wife|girl)\b/i
const MALE = /\b(he|his|man|male|father|dad|husband|boy)\b/i
function isFemale(t: Twin) {
  const txt = `${t.segment} ${t.occupation} ${t.values} ${t.provenance}`
  if (FEMALE.test(txt) && !MALE.test(txt)) return true
  if (MALE.test(txt) && !FEMALE.test(txt)) return false
  const first = t.name.split(/\s+/)[0] ?? ''
  if (/[aeiy]$/i.test(first) && !/^(mike|jamie|joe|dave|steve|kai|ryo|kenji|eli|levi|ali|rory|guy|jay|ray|harry|charlie|freddie|archie|alfie|ollie|riley|toby|dele|jesse|louie)$/i.test(first)) return true
  if (first.length >= 2) return (hash(first) & 3) === 0
  return (hash(t.id) & 1) === 0
}

function ageOf(t: Twin) {
  const m = /\d+/.exec(t.age_band)
  return m ? Number(m[0]) : 35
}

const W = 1200
const H = 580
const WALL = 130

interface Placed {
  t: Twin
  x: number
  y: number
  h: number
  female: boolean
  hair: number
  color: string
}

function Stick({ p, on, onEnter, onLeave, onClick }: { p: Placed; on: boolean; onEnter: () => void; onLeave: () => void; onClick: () => void }) {
  const { h, color, female, hair } = p
  const r = h * 0.11
  const headY = -h + r
  const neck = -h + 2 * r
  const shoulder = neck + h * 0.06
  const hip = -h * 0.42
  const armY = -h * 0.48 + (hair % 3) * 2
  const legW = h * 0.12
  return (
    <g transform={`translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`}>
    <g
      className={'stick' + (on ? ' on' : '')}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
      role="button"
      aria-label={`${p.t.name}, ${p.t.age_band}`}
    >
      <rect className="hit" x={-h * 0.28} y={-h - 4} width={h * 0.56} height={h + 8} />
      <ellipse className="shadow" cx={0} cy={1} rx={h * 0.2} ry={h * 0.035} />
      {/* legs */}
      <path className="body" d={`M0 ${female ? -h * 0.3 : hip} L${-legW} 0 M0 ${female ? -h * 0.3 : hip} L${legW} 0`} />
      {/* arms */}
      <path className="body" d={`M${-h * 0.2} ${armY} L0 ${shoulder} L${h * 0.2} ${armY}`} />
      {female ? (
        <path className="dress" d={`M0 ${neck} L${-h * 0.17} ${-h * 0.26} L${h * 0.17} ${-h * 0.26} Z`} fill={color} fillOpacity={0.45} />
      ) : (
        <>
          <path className="body" d={`M0 ${neck} L0 ${hip}`} />
          <path d={`M0 ${shoulder} L0 ${hip + 2}`} stroke={color} strokeWidth={5} strokeLinecap="round" opacity={0.55} />
        </>
      )}
      {/* hair behind head (long) */}
      {female && hair % 2 === 0 && <path className="hair" d={`M${-r * 1.1} ${headY} Q${-r * 1.3} ${headY + r * 2.2} ${-r * 0.2} ${headY + r * 1.6} L${r * 0.2} ${headY + r * 1.6} Q${r * 1.3} ${headY + r * 2.2} ${r * 1.1} ${headY} Z`} />}
      <circle className="head" cx={0} cy={headY} r={r} fill={`color-mix(in srgb, ${color} 22%, var(--paper))`} />
      {/* hair on top */}
      {(female || hair % 4 !== 3) && (
        <path className="hair" d={`M${-r * 1.05} ${headY - r * 0.05} A${r * 1.05} ${r * 1.05} 0 0 1 ${r * 1.05} ${headY - r * 0.05} Q0 ${headY - r * (female ? 0.45 : 0.6)} ${-r * 1.05} ${headY - r * 0.05} Z`} />
      )}
      {female && hair % 2 === 1 && <circle className="hair" cx={r * 0.2} cy={headY - r * 1.15} r={r * 0.45} />}
      {on && <circle className="badge" cx={0} cy={-h - r * 0.9} r={4} fill="var(--violet)" />}
    </g>
    </g>
  )
}

export function CrowdScreen() {
  const { state, openAd } = useRun()
  const [search] = useSearchParams()
  const [sel, setSel] = useState<string | null>(search.get('twin'))
  const [hover, setHover] = useState<string | null>(null)
  const twins = Object.values(state.twins)
  const islands = Array.from(new Set([...islandsOf(state), ...twins.map((t) => t.island)])).filter((i) => twins.some((t) => t.island === i))
  const byIsland = useMemo(() => {
    const m: Record<string, Twin[]> = {}
    for (const t of Object.values(state.twins)) (m[t.island] ??= []).push(t)
    for (const k of Object.keys(m)) m[k].sort((a, b) => hash(a.id) - hash(b.id))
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

  const placed = useMemo(() => {
    const out: Placed[] = []
    const n = islands.length || 1
    const colW = W / n
    islands.forEach((isl, gi) => {
      const list = byIsland[isl] ?? []
      const perRow = Math.max(1, Math.ceil(Math.sqrt(list.length * 1.8)))
      const rows = Math.ceil(list.length / perRow)
      list.forEach((t, i) => {
        const row = Math.floor(i / perRow)
        const col = i % perRow
        const inRow = Math.min(perRow, list.length - row * perRow)
        const depth = rows <= 1 ? 1 : row / (rows - 1) // 0 = back, 1 = front
        const scale = 0.78 + 0.22 * depth
        const span = colW * (0.62 + 0.2 * depth)
        const hh = hash(t.id)
        const jitter = ((hh % 100) / 100 - 0.5) * 14
        const x = gi * colW + colW / 2 + (inRow <= 1 ? 0 : (col / (inRow - 1) - 0.5) * span) + jitter
        const y = WALL + 120 + depth * (H - WALL - 160) + ((hh >> 8) % 12)
        const age = ageOf(t)
        const ageF = age < 18 ? 0.8 : age > 65 ? 0.94 : 1
        const heightF = 0.86 + ((hh >> 4) % 100) / 100 * 0.3
        out.push({ t, x, y, h: 92 * scale * ageF * heightF, female: isFemale(t), hair: hh >> 12, color: islandColor(isl) })
      })
    })
    return out.sort((a, b) => a.y - b.y)
  }, [islands, byIsland])

  const feed = useMemo(() => {
    const all: { twin: Twin; seq: number; would: string; quote: string; ad_id: string }[] = []
    for (const [id, rs] of Object.entries(state.twinReactions)) {
      const twin = state.twins[id]
      if (!twin) continue
      for (const r of rs) all.push({ twin, seq: r.seq, would: r.would, quote: r.quote, ad_id: r.ad_id })
    }
    return all.sort((a, b) => b.seq - a.seq).slice(0, 14)
  }, [state.twinReactions, state.twins])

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
  const shownId = hover ?? sel
  const shown = shownId ? placed.find((p) => p.t.id === shownId) : undefined
  const reactions = shown ? [...(state.twinReactions[shown.t.id] ?? [])].sort((a, b) => b.seq - a.seq) : []
  const colW = W / (islands.length || 1)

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
          <span>hover a person to meet them · click to pin</span>
        </div>
      )}

      <div className="crowd-room-wrap">
        <div className="crowd-room" onClick={() => setSel(null)}>
          <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="The crowd room: one stick figure per simulated twin, grouped by market">
            <rect className="room-wall" x={0} y={0} width={W} height={WALL} rx={12} />
            <path className="room-floor" d={`M0 ${WALL} L${W} ${WALL} L${W} ${H - 12} Q${W} ${H} ${W - 12} ${H} L12 ${H} Q0 ${H} 0 ${H - 12} Z`} />
            {islands.map((isl, gi) => {
              const cx = gi * colW + colW / 2
              const c = islandColor(isl)
              const n = byIsland[isl]?.length ?? 0
              const info = state.crowdInfo[isl]
              return (
                <g key={isl}>
                  {gi > 0 && <line x1={gi * colW} y1={WALL + 20} x2={gi * colW} y2={H - 20} stroke="var(--line)" strokeDasharray="4 6" />}
                  <ellipse cx={cx} cy={WALL + 120 + (H - WALL - 160) / 2 + 20} rx={colW * 0.44} ry={(H - WALL) * 0.42} fill={c} opacity={0.07} />
                  <rect x={cx - 70} y={34} width={140} height={4} rx={2} fill={c} opacity={0.8} />
                  <text className="room-label" x={cx} y={68} textAnchor="middle" fill={c}>
                    {isl}
                  </text>
                  <text className="room-sub" x={cx} y={92} textAnchor="middle">
                    {ISLAND_SUBTITLE[isl] ?? 'market'} · {info ? `${info.reused} reused · ${info.new} new` : `${n} twins`}
                  </text>
                </g>
              )
            })}
            {placed.map((p) => (
              <Stick
                key={p.t.id}
                p={p}
                on={p.t.id === sel || p.t.id === hover}
                onEnter={() => setHover(p.t.id)}
                onLeave={() => setHover(null)}
                onClick={() => setSel(sel === p.t.id ? null : p.t.id)}
              />
            ))}
          </svg>

          {shown && (
            <div
              className="crowd-tip"
              onClick={(e) => e.stopPropagation()}
              onMouseEnter={() => setHover(shown.t.id)}
              onMouseLeave={() => setHover(null)}
              style={{
                top: `${Math.max(2, Math.min(58, ((shown.y - shown.h) / H) * 100 - 10))}%`,
                ...(shown.x > W / 2 ? { right: `${((W - shown.x) / W) * 100 + 4}%` } : { left: `${(shown.x / W) * 100 + 4}%` }),
              }}
            >
              <div className="row" style={{ alignItems: 'baseline' }}>
                <span className="mono-meta" style={{ color: shown.color }}>
                  {shown.t.island} · {reused(shown.t, state.id) ? `seen in ${shown.t.runs_seen} runs` : 'new this run'}
                </span>
                <span className="spacer" />
                {sel === shown.t.id && (
                  <button className="sm ghost" onClick={() => setSel(null)}>
                    ✕
                  </button>
                )}
              </div>
              <h3>
                {shown.t.name}, {shown.t.age_band}
              </h3>
              <div className="small muted">
                {shown.t.occupation} · {shown.t.segment}
              </div>
              {shown.t.values && <div className="small">Values: {shown.t.values}</div>}
              {shown.t.interests.length > 0 && (
                <div className="tags">
                  {shown.t.interests.slice(0, 6).map((x) => (
                    <span key={x}>{x}</span>
                  ))}
                </div>
              )}
              <div className="tiny" style={{ color: 'var(--amtext)' }}>
                <span className="sim-tag">SIM</span>
                {shown.t.provenance || HONEST}
              </div>
              <h4 className="caps muted" style={{ margin: '0.3rem 0 0' }}>
                Reactions · {reactions.length}
              </h4>
              {reactions.length === 0 && <div className="faint small">No reactions in this run yet.</div>}
              <div style={{ maxHeight: 200, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: '0.45rem' }}>
                {reactions.slice(0, sel === shown.t.id ? 20 : 3).map((r) => {
                  const ad = state.ads[r.ad_id]
                  return (
                    <div key={r.seq} className="col" style={{ gap: '0.1rem' }}>
                      <div className="row" style={{ gap: '0.4rem', alignItems: 'center' }}>
                        <span className={'would ' + r.would}>{r.would === 'ignore' ? 'ignored' : `would ${r.would}`}</span>
                        <span className="small" style={{ cursor: ad ? 'pointer' : undefined }} onClick={() => ad && openAd(ad.id)}>
                          {ad?.headline ?? r.ad_id}
                        </span>
                        <span className="mono-meta">{dot2(r.score)}</span>
                      </div>
                      {r.quote && <span className="q">“{r.quote}”</span>}
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </div>

        <aside className="crowd-feed">
          <h4 className="caps muted" style={{ margin: 0 }}>
            Latest reactions
          </h4>
          {feed.length === 0 && <div className="faint small">The room is quiet — no reactions yet.</div>}
          {feed.map((f) => (
            <div key={f.seq} className="item" onMouseEnter={() => setHover(f.twin.id)} onMouseLeave={() => setHover(null)} onClick={() => setSel(f.twin.id)}>
              <div className="who">
                <i style={{ background: islandColor(f.twin.island) }} />
                {f.twin.name}
                <span className="spacer" />
                <span className={'would ' + f.would}>{f.would === 'ignore' ? 'ignored' : f.would}</span>
              </div>
              {f.quote && <span className="q">“{f.quote}”</span>}
            </div>
          ))}
        </aside>
      </div>
    </div>
  )
}
