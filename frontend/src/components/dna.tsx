// Design-language primitives from docs/design/landing_reference.html:
// the finch logo, DNA double-helix links and the helix "crowd" bar chart.

export function Finch({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="30 40 150 150" aria-hidden="true" className="finch">
      <ellipse className="fv" cx="116" cy="136" rx="44" ry="34" />
      <circle className="fv" cx="96" cy="92" r="40" />
      <polygon className="fa" points="70,82 42,96 72,106" />
      <circle className="fe" cx="86" cy="86" r="5" />
    </svg>
  )
}

export type StrandKind = 'survivor' | 'advanced' | 'out'

/** Two strands twisted around a horizontal S-curve from (x1,y1) to (x2,y2), plus rungs. */
export function helixGeometry(x1: number, y1: number, x2: number, y2: number, amp = 5, period = 22) {
  const mx = (x1 + x2) / 2
  const bez = (t: number) => {
    const u = 1 - t
    const x = u * u * u * x1 + 3 * u * u * t * mx + 3 * u * t * t * mx + t * t * t * x2
    const y = u * u * u * y1 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y2
    const dx = 3 * u * u * (mx - x1) + 3 * t * t * (x2 - mx)
    const dy = 6 * u * t * (y2 - y1)
    const len = Math.hypot(dx, dy) || 1
    return { x, y, nx: -dy / len, ny: dx / len }
  }
  // approximate arc length to pick a whole number of half-turns (strands meet at both ends)
  let L = 0
  let prev = bez(0)
  for (let i = 1; i <= 24; i++) {
    const p = bez(i / 24)
    L += Math.hypot(p.x - prev.x, p.y - prev.y)
    prev = p
  }
  const halfTurns = Math.max(2, Math.round((L / period) * 2))
  const steps = Math.max(24, halfTurns * 8)
  let a = ''
  let b = ''
  const rungs: [number, number, number, number][] = []
  for (let i = 0; i <= steps; i++) {
    const t = i / steps
    const p = bez(t)
    const o = amp * Math.sin(Math.PI * halfTurns * t)
    const ax = p.x + p.nx * o
    const ay = p.y + p.ny * o
    const bx = p.x - p.nx * o
    const by = p.y - p.ny * o
    a += `${i ? 'L' : 'M'}${ax.toFixed(1)} ${ay.toFixed(1)} `
    b += `${i ? 'L' : 'M'}${bx.toFixed(1)} ${by.toFixed(1)} `
    if (i % 4 === 2 && Math.abs(o) > amp * 0.35) rungs.push([ax, ay, bx, by])
  }
  return { a, b, rungs }
}

export function HelixLink({
  from,
  to,
  kind,
  amp,
}: {
  from: [number, number]
  to: [number, number]
  kind: StrandKind
  amp?: number
}) {
  const g = helixGeometry(from[0], from[1], to[0], to[1], amp ?? (kind === 'out' ? 4 : 5))
  const [ca, cb, rung] =
    kind === 'survivor' ? ['sa', 'sv', 'rv'] : kind === 'advanced' ? ['sv', 'si', 'rv'] : ['sd', 'sd', 'rd']
  return (
    <g className={`helix helix-${kind}`}>
      {g.rungs.map(([x1, y1, x2, y2], i) => (
        <line key={i} className={rung} x1={x1} y1={y1} x2={x2} y2={y2} />
      ))}
      <path className={cb} d={g.b} />
      <path className={ca} d={g.a} />
    </g>
  )
}

/** Decorative horizontal helix strip (section divider). */
export function HelixStrip({ height = 28, turns = 14 }: { height?: number; turns?: number }) {
  const W = 1200
  const g = helixGeometry(0, height / 2, W, height / 2, height / 2 - 4, W / turns)
  return (
    <svg className="helix-strip" viewBox={`0 0 ${W} ${height}`} preserveAspectRatio="none" aria-hidden="true">
      {g.rungs.map(([x1, y1, x2, y2], i) => (
        <line key={i} className="rv" x1={x1} y1={y1} x2={x2} y2={y2} />
      ))}
      <path className="sv" d={g.b} />
      <path className="sa" d={g.a} />
    </svg>
  )
}

export interface CrowdBucket {
  label: string
  n: number
  tone: 'amber' | 'violet' | 'grey'
}

/** The reference's "crowd" chart: one base pair per person between two strands, coloured by reaction. */
export function CrowdHelix({ buckets, height = 84 }: { buckets: CrowdBucket[]; height?: number }) {
  const total = buckets.reduce((s, b) => s + b.n, 0)
  if (total < 3) return null
  const W = 320
  const pad = 6
  const step = (W - pad * 2) / Math.max(total, 1)
  const amp = height / 2 - 8
  const mid = height / 2
  const halfTurns = Math.max(4, Math.round(total / 3))
  const yA = (x: number) => mid + amp * Math.sin((Math.PI * halfTurns * (x - pad)) / (W - pad * 2))
  const tones: CrowdBucket['tone'][] = []
  for (const b of buckets) for (let i = 0; i < b.n; i++) tones.push(b.tone)
  let a = ''
  let c = ''
  for (let i = 0; i <= 120; i++) {
    const x = pad + ((W - pad * 2) * i) / 120
    a += `${i ? 'L' : 'M'}${x.toFixed(1)} ${yA(x).toFixed(1)} `
    c += `${i ? 'L' : 'M'}${x.toFixed(1)} ${(2 * mid - yA(x)).toFixed(1)} `
  }
  return (
    <svg className="crowd" viewBox={`0 0 ${W} ${height}`} preserveAspectRatio="none" aria-hidden="true">
      {tones.map((t, i) => {
        const x = pad + step * (i + 0.5)
        const y1 = yA(x)
        const y2 = 2 * mid - y1
        return <line key={i} className={t === 'amber' ? 'ra' : t === 'violet' ? 'ri' : 'rx'} x1={x} x2={x} y1={y1} y2={y2} />
      })}
      <path className="sv" d={c} />
      <path className="sa" d={a} />
    </svg>
  )
}

const WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen', 'Twenty']
export const numberWord = (n: number) => WORDS[n] ?? String(n)

/** ".81" style mono score */
export const dot2 = (v: number | null | undefined) => (v == null ? '—' : v >= 1 ? '1.0' : '.' + String(Math.round(v * 100)).padStart(2, '0'))
