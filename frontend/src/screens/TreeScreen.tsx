import { useMemo } from 'react'
import * as d3 from 'd3'
import { useRun } from '../state/context'
import { islandsOf, type RunState } from '../state/reducer'
import { islandColor } from '../theme'
import { primaryFitness, primaryFitnessKind, type Ad } from '../types'

const W = 1100
const H = 820
const M = { l: 90, r: 40, t: 40, b: 40 }

function layout(state: RunState) {
  const islands = islandsOf(state)
  const nGen = Math.max(state.brief.generations, ...state.generations.map((g) => g.index + 1), 1)
  const x = d3
    .scaleLinear()
    .domain([0, Math.max(1, nGen - 1)])
    .range([M.l, W - M.r])
  const band = (H - M.t - M.b) / Math.max(1, islands.length)
  const pos: Record<string, { x: number; y: number; ad: Ad }> = {}
  for (const g of state.generations) {
    for (const [bi, isl] of islands.entries()) {
      const ads = g.ad_ids.map((id) => state.ads[id]).filter((a) => a && a.island === isl)
      const n = ads.length
      ads.forEach((ad, i) => {
        const y = M.t + bi * band + ((i + 0.5) / Math.max(n, 1)) * band
        pos[ad.id] = { x: x(g.index), y, ad }
      })
    }
  }
  return { islands, nGen, x, band, pos }
}

function stats(state: RunState) {
  const islands = islandsOf(state)
  const out: { island: string; gen: number; best: number; mean: number }[] = []
  for (const g of state.generations) {
    for (const isl of islands) {
      const vals = g.ad_ids
        .map((id) => state.ads[id])
        .filter((a) => a && a.island === isl && primaryFitnessKind(a) !== null)
        .map(primaryFitness)
      if (!vals.length) continue
      out.push({ island: isl, gen: g.index, best: d3.max(vals) ?? 0, mean: d3.mean(vals) ?? 0 })
    }
  }
  return out
}

export function TreeScreen() {
  const { state, openAd } = useRun()
  const L = useMemo(() => layout(state), [state])
  const S = useMemo(() => stats(state), [state])
  const link = d3
    .linkHorizontal<{ source: [number, number]; target: [number, number] }, [number, number]>()
    .source((d) => d.source)
    .target((d) => d.target)
  const star = d3.symbol(d3.symbolStar, 340)()
  const winner = state.winnerId

  // fitness chart
  const CW = 500
  const CH = 380
  const cm = { l: 44, r: 16, t: 20, b: 34 }
  const cx = d3
    .scaleLinear()
    .domain([0, Math.max(1, L.nGen - 1)])
    .range([cm.l, CW - cm.r])
  const cy = d3
    .scaleLinear()
    .domain([0, 1])
    .range([CH - cm.b, cm.t])
  const line = d3
    .line<{ gen: number; v: number }>()
    .x((d) => cx(d.gen))
    .y((d) => cy(d.v))

  if (state.eventCount === 0) return <div className="empty">No lineage yet.</div>

  return (
    <div className="tree-wrap">
      <div className="panel" style={{ padding: '0.6rem' }}>
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h2>Family tree</h2>
          <span className="small muted">
            x = generation · colour = island · grey = dead · ★ = finalist · click a node for its autopsy
          </span>
        </div>
        <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'calc(100vh - 190px)' }}>
          {L.islands.map((isl, i) => (
            <g key={isl}>
              <rect x={0} y={M.t + i * L.band} width={W} height={L.band} fill={i % 2 ? '#ffffff05' : 'transparent'} />
              <text x={10} y={M.t + i * L.band + 24} fill={islandColor(isl)} fontFamily="var(--serif)" fontSize={22} fontWeight={700}>
                {isl}
              </text>
            </g>
          ))}
          {Array.from({ length: L.nGen }, (_, g) => (
            <text key={g} x={L.x(g)} y={22} fill="#b3a990" textAnchor="middle" fontSize={16} fontWeight={600}>
              Gen {g}
            </text>
          ))}
          <g fill="none">
            {Object.values(L.pos).flatMap(({ ad, x, y }) =>
              ad.parents
                .filter((p) => L.pos[p])
                .map((p) => {
                  const dead = ad.status === 'dead' || ad.status === 'vetoed'
                  const migrant = L.pos[p].ad.island !== ad.island
                  return (
                    <path
                      key={ad.id + p}
                      d={link({ source: [L.pos[p].x, L.pos[p].y], target: [x, y] }) ?? ''}
                      stroke={dead ? '#4a463e' : islandColor(L.pos[p].ad.island)}
                      strokeOpacity={dead ? 0.35 : 0.6}
                      strokeWidth={ad.origin === 'elite' ? 3 : 1.6}
                      strokeDasharray={migrant ? '6 4' : undefined}
                    />
                  )
                }),
            )}
          </g>
          {Object.values(L.pos).map(({ ad, x, y }) => {
            const dead = ad.status === 'dead' || ad.status === 'vetoed'
            const fill = dead ? '#5d584e' : islandColor(ad.island)
            const fin = state.finals.finalist_ids.includes(ad.id)
            const title = `${ad.species_name} (${ad.island}, g${ad.generation}) — ${ad.status}${ad.cause_of_death ? ': ' + ad.cause_of_death : ''}`
            return (
              <g key={ad.id} transform={`translate(${x},${y})`} onClick={() => openAd(ad.id)} style={{ cursor: 'pointer' }}>
                <title>{title}</title>
                {fin ? (
                  <path d={star ?? ''} fill={ad.id === winner ? '#e3b95a' : fill} stroke="#e3b95a" strokeWidth={2} transform={ad.id === winner ? 'scale(1.5)' : undefined} />
                ) : (
                  <circle
                    className="node"
                    r={ad.status === 'rescued' ? 10 : 8}
                    fill={fill}
                    stroke={ad.status === 'rescued' ? '#e3b95a' : ad.status === 'vetoed' ? '#ef5b4f' : '#0e0d0b'}
                    strokeWidth={ad.status === 'rescued' || ad.status === 'vetoed' ? 3 : 1.5}
                  />
                )}
                {(fin || ad.status === 'rescued') && (
                  <text x={14} y={5} fontSize={14} fill="#f4ecda" fontStyle="italic" fontFamily="var(--serif)">
                    {ad.species_name}
                  </text>
                )}
              </g>
            )
          })}
        </svg>
      </div>

      <div className="col">
        <div className="panel">
          <h3>Fitness by generation</h3>
          <div className="tiny muted">solid = best · dashed = mean · primary score (simulated crowd)</div>
          <svg viewBox={`0 0 ${CW} ${CH}`} style={{ width: '100%' }}>
            {[0, 0.25, 0.5, 0.75, 1].map((t) => (
              <g key={t}>
                <line x1={cm.l} x2={CW - cm.r} y1={cy(t)} y2={cy(t)} stroke="#2e2a22" />
                <text x={cm.l - 8} y={cy(t) + 4} fill="#7d7563" fontSize={12} textAnchor="end">
                  {Math.round(t * 100)}
                </text>
              </g>
            ))}
            {Array.from({ length: L.nGen }, (_, g) => (
              <text key={g} x={cx(g)} y={CH - 10} fill="#7d7563" fontSize={12} textAnchor="middle">
                g{g}
              </text>
            ))}
            {L.islands.map((isl) => {
              const pts = S.filter((s) => s.island === isl)
              const c = islandColor(isl)
              return (
                <g key={isl}>
                  <path d={line(pts.map((p) => ({ gen: p.gen, v: p.best }))) ?? ''} stroke={c} strokeWidth={3} fill="none" />
                  <path d={line(pts.map((p) => ({ gen: p.gen, v: p.mean }))) ?? ''} stroke={c} strokeWidth={2} strokeDasharray="6 5" fill="none" />
                  {pts.map((p) => (
                    <circle key={p.gen} cx={cx(p.gen)} cy={cy(p.best)} r={4.5} fill={c} />
                  ))}
                </g>
              )
            })}
          </svg>
          <div className="row wrap small">
            {L.islands.map((isl) => {
              const last = S.filter((s) => s.island === isl).at(-1)
              return (
                <span key={isl} className="row" style={{ gap: '0.3rem' }}>
                  <span className="dot" style={{ background: islandColor(isl) }} /> {isl}
                  {last && (
                    <span className="muted">
                      best {Math.round(last.best * 100)} / mean {Math.round(last.mean * 100)}
                    </span>
                  )}
                </span>
              )
            })}
          </div>
        </div>
        <div className="panel small">
          <h3>Legend</h3>
          <div className="col" style={{ gap: '0.25rem' }}>
            <span>Thick link = elite copied unchanged · dashed link = migrant between islands</span>
            <span>Gold ring = rescued by the breeder · red ring = vetoed lineage</span>
            <span>Big gold star = the winner</span>
          </div>
        </div>
      </div>
    </div>
  )
}
