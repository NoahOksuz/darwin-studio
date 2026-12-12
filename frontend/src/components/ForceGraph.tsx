// Canvas + d3-force view of the gene bank graph (CONTRACT §9). Smooth at ~400 nodes:
// one canvas, the simulation stops once it cools, labels only for big / hovered / selected nodes.
import { useEffect, useRef, useState } from 'react'
import * as d3 from 'd3'
import type { GraphEdge, GraphNode } from '../api'
import { islandColor } from '../theme'

// ------------------------------------------------------------------ visual language

export const NODE_TYPES = ['Idea', 'Run', 'Island', 'Lesson', 'Ad', 'Gene', 'Finding', 'Source', 'Competitor', 'IslandProfile', 'Twin', 'Verdict'] as const

export const TYPE_COLOR: Record<string, string> = {
  Idea: '#6D4AFF', // violet: the accent
  Run: '#8A839C', // muted ink
  Island: '#5F5872',
  Lesson: '#2E9E6B', // works (fails = red, see nodeColor)
  Ad: '#B98A4E', // drawn in island colour; legend uses this
  Gene: '#8C9A3C', // olive
  Finding: '#B07AE0', // lilac
  Source: '#A49DB4', // grey-lilac
  Competitor: '#F2A33A', // amber
  IslandProfile: '#3E9C8F', // teal
  Twin: '#E0A050', // amber-ish: a simulated crowd twin (person glyph)
  Verdict: '#6D4AFF', // violet square: a Jev verdict
}
const FALLBACK = '#9A93A8'
export const LESSON_FAILS = '#D9453A'

export const TYPE_HINT: Record<string, string> = {
  Idea: 'an idea a human typed in',
  Run: 'one evolutionary run',
  Island: 'a market',
  Lesson: 'distilled from a run (green works · red fails)',
  Ad: 'a bred ad (island colour, size = fitness)',
  Gene: 'a gene value',
  Finding: 'a research finding',
  Source: 'a web source',
  Competitor: 'a competitor',
  IslandProfile: 'a researched market profile',
  Twin: 'a simulated crowd twin (AI-synthesised, not a real person), reused across runs',
  Verdict: "Jev's verdict (independent judge agent) on an idea or an ad",
}

interface EdgeStyle {
  color: string
  width: number
  dash?: number[]
  alpha: number
  flow?: boolean
}
export const EDGE_STYLE: Record<string, EdgeStyle> = {
  EXPLORES: { color: '#6D4AFF', width: 2.2, alpha: 0.7 },
  LEARNED: { color: '#2E9E6B', width: 1.6, alpha: 0.7, flow: true },
  USED_LESSON: { color: '#F2A33A', width: 2, alpha: 0.95, dash: [5, 4], flow: true },
  PARENT_OF: { color: '#F2A33A', width: 1.4, alpha: 0.6 },
  INSPIRED_BY: { color: '#B07AE0', width: 1, alpha: 0.5, dash: [3, 3] },
  EVIDENCED_BY: { color: '#9A93A8', width: 0.8, alpha: 0.45, dash: [1, 3] },
  HAS_GENE: { color: '#8C9A3C', width: 0.6, alpha: 0.3 },
  ABOUT_GENE: { color: '#8C9A3C', width: 1, alpha: 0.5, dash: [2, 2] },
  CITES: { color: '#9A93A8', width: 0.7, alpha: 0.4, dash: [4, 3] },
  ABOUT: { color: '#9A93A8', width: 0.5, alpha: 0.25 },
  ON_ISLAND: { color: '#9A93A8', width: 0.5, alpha: 0.2 },
  ACTIVE_IN: { color: '#F2A33A', width: 0.6, alpha: 0.3 },
  KILLED_BY: { color: '#D9453A', width: 1.1, alpha: 0.55, dash: [6, 3] },
  RESEARCHED: { color: '#8A839C', width: 0.5, alpha: 0.18 },
  BRED: { color: '#8A839C', width: 0.5, alpha: 0.2 },
  LIVES_IN: { color: '#E0A050', width: 0.5, alpha: 0.22 },
  ASSEMBLED: { color: '#8A839C', width: 0.5, alpha: 0.2 },
  DERIVED_FROM: { color: '#B07AE0', width: 0.7, alpha: 0.35, dash: [2, 3] },
  REACTED_TO: { color: '#B9B3C6', width: 1, alpha: 0.55 },
  JUDGES: { color: '#6D4AFF', width: 1.2, alpha: 0.6, dash: [4, 2] },
}
/** REACTED_TO edges are coloured by what the twin would do (props.would). */
export const WOULD_COLOR: Record<string, string> = { buy: '#F2A33A', share: '#6D4AFF', ignore: '#B9B3C6' }
const EDGE_FALLBACK: EdgeStyle = { color: '#9A93A8', width: 0.6, alpha: 0.25 }
const isDark = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-color-scheme: dark)').matches
/** canvas can't read light-dark(): resolve the paper / ink pair per draw */
const canvasInk = () => (isDark() ? { paper: '#1D1930', ink: '#EEEAF7', halo: 'rgba(29,25,48,0.9)', veil: 'rgba(29,25,48,0.6)' } : { paper: '#FFFFFF', ink: '#1C1830', halo: 'rgba(255,255,255,0.92)', veil: 'rgba(255,255,255,0.6)' })
export const edgeStyle = (t: string) => EDGE_STYLE[t] ?? EDGE_FALLBACK

const num = (x: unknown): number | null => {
  const n = typeof x === 'number' ? x : typeof x === 'string' && x.trim() !== '' ? Number(x) : NaN
  return Number.isFinite(n) ? n : null
}

/** An Ad node's fitness: props.fitness as a number, or the primary judge out of a fitness map. */
export function adFitness(p: Record<string, unknown>): number | null {
  const f = p.fitness ?? p.primary_fitness ?? p.score
  if (f && typeof f === 'object') {
    const m = f as Record<string, unknown>
    return num(m.ensemble) ?? num(m.mirofish) ?? num(m.local_crowd) ?? null
  }
  return num(f)
}

export function nodeColor(n: GraphNode): string {
  if (n.type === 'Lesson') return n.props.polarity === 'fails' ? LESSON_FAILS : TYPE_COLOR.Lesson
  if (n.type === 'Ad' || n.type === 'Island' || n.type === 'IslandProfile') {
    const isl = (n.props.island ?? (n.type === 'Island' ? n.props.name ?? n.label : null)) as string | null
    if (isl) return n.type === 'IslandProfile' ? TYPE_COLOR.IslandProfile : islandColor(isl)
  }
  return TYPE_COLOR[n.type] ?? FALLBACK
}

export function nodeRadius(n: GraphNode): number {
  switch (n.type) {
    case 'Island':
      return 17
    case 'Idea':
      return 15
    case 'Run':
      return 11.5
    case 'Lesson': {
      const t = num(n.props.total) ?? 0
      return Math.min(14, 5 + Math.sqrt(t) * 2.2)
    }
    case 'Ad': {
      const f = adFitness(n.props)
      return f == null ? 4.5 : 3.5 + Math.max(0, Math.min(1, f)) * 7
    }
    case 'Competitor':
    case 'IslandProfile':
      return 5.5
    case 'Finding':
      return 4.5
    case 'Gene':
      return 4
    case 'Twin':
      return 4.5
    case 'Verdict':
      return 3.8
    case 'Source':
      return 3.5
    default:
      return 4
  }
}

/** Does a node belong to the run being viewed? */
export function ownedBy(n: GraphNode, runId: string): boolean {
  if (!runId) return false
  return String(n.props.run_id ?? '') === runId || n.id === runId || n.id === `Run:${runId}` || (n.type === 'Run' && (n.label === runId || n.props.id === runId))
}

// ------------------------------------------------------------------ component

type SimNode = d3.SimulationNodeDatum & GraphNode & { r: number; color: string; level: number }
type SimLink = d3.SimulationLinkDatum<SimNode> & { type: string; source: SimNode; target: SimNode; would?: string }

export interface ForceGraphProps {
  nodes: GraphNode[]
  edges: GraphEdge[]
  runId: string
  hiddenTypes: Set<string>
  selectedId: string | null
  onSelect: (id: string | null) => void
  /** bump to re-fit the view */
  fitKey?: number
}

const LABEL_R = 11

export function ForceGraph({ nodes, edges, runId, hiddenTypes, selectedId, onSelect, fitKey = 0 }: ForceGraphProps) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const posRef = useRef(new Map<string, { x: number; y: number }>())
  const simRef = useRef<d3.Simulation<SimNode, SimLink> | null>(null)
  const dataRef = useRef<{ nodes: SimNode[]; links: SimLink[] }>({ nodes: [], links: [] })
  const tRef = useRef<d3.ZoomTransform>(d3.zoomIdentity)
  const zoomRef = useRef<d3.ZoomBehavior<HTMLCanvasElement, unknown> | null>(null)
  const sizeRef = useRef({ w: 800, h: 600 })
  const hoverRef = useRef<SimNode | null>(null)
  const viewRef = useRef({ hiddenTypes, selectedId })
  viewRef.current = { hiddenTypes, selectedId }
  const drawRef = useRef<() => void>(() => {})
  const [tip, setTip] = useState<{ x: number; y: number; n: SimNode } | null>(null)
  const onSelectRef = useRef(onSelect)
  onSelectRef.current = onSelect
  const fittedRef = useRef(false)

  // ---- draw
  useEffect(() => {
    const canvas = canvasRef.current!
    const ctx = canvas.getContext('2d')!
    let dashOffset = 0
    const draw = () => {
      const INK = canvasInk()
      const { w, h } = sizeRef.current
      const dpr = window.devicePixelRatio || 1
      const { nodes: ns, links } = dataRef.current
      const { hiddenTypes: hid, selectedId: sel } = viewRef.current
      const t = tRef.current
      const hover = hoverRef.current
      const focus = hover ?? (sel ? ns.find((n) => n.id === sel) ?? null : null)
      const nbr = new Set<string>()
      if (focus) {
        nbr.add(focus.id)
        for (const l of links) {
          if (l.source.id === focus.id) nbr.add(l.target.id)
          if (l.target.id === focus.id) nbr.add(l.source.id)
        }
      }
      const alphaOf = (n: SimNode) => (focus ? (nbr.has(n.id) ? 1 : 0.12) : n.level === 2 ? 1 : n.level === 1 ? 0.75 : n.level === -1 ? 0.9 : 0.28)

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, w, h)
      ctx.translate(t.x, t.y)
      ctx.scale(t.k, t.k)

      // edges
      ctx.lineCap = 'round'
      for (const l of links) {
        const s = l.source, g = l.target
        if (hid.has(s.type) || hid.has(g.type) || s.x == null || g.x == null) continue
        const st = edgeStyle(l.type)
        const hot = focus && (s.id === focus.id || g.id === focus.id)
        const a = Math.min(alphaOf(s), alphaOf(g))
        ctx.globalAlpha = hot ? Math.min(1, st.alpha + 0.4) : st.alpha * a
        ctx.strokeStyle = l.would ? WOULD_COLOR[l.would] ?? st.color : st.color
        ctx.lineWidth = (hot ? st.width + 0.8 : st.width) / Math.sqrt(t.k)
        if (st.dash) ctx.setLineDash(st.dash.map((d) => d / Math.sqrt(t.k)))
        else if (st.flow && (s.level > 0 || g.level > 0 || hot)) ctx.setLineDash([6 / Math.sqrt(t.k), 5 / Math.sqrt(t.k)])
        else ctx.setLineDash([])
        ctx.lineDashOffset = st.flow ? -dashOffset / Math.sqrt(t.k) : 0
        ctx.beginPath()
        ctx.moveTo(s.x!, s.y!)
        ctx.lineTo(g.x!, g.y!)
        ctx.stroke()
      }
      ctx.setLineDash([])

      // nodes
      for (const n of ns) {
        if (hid.has(n.type) || n.x == null) continue
        const a = alphaOf(n)
        ctx.globalAlpha = a
        ctx.fillStyle = n.color
        ctx.beginPath()
        if (n.type === 'Lesson') {
          const r = n.r * 1.15
          ctx.moveTo(n.x, n.y! - r)
          ctx.lineTo(n.x + r, n.y!)
          ctx.lineTo(n.x, n.y! + r)
          ctx.lineTo(n.x - r, n.y!)
          ctx.closePath()
        } else if (n.type === 'Gene' || n.type === 'Verdict') {
          ctx.rect(n.x - n.r, n.y! - n.r, n.r * 2, n.r * 2)
        } else if (n.type === 'Twin') {
          // a tiny person: head + shoulders
          ctx.arc(n.x, n.y! - n.r * 0.55, n.r * 0.55, 0, Math.PI * 2)
          ctx.moveTo(n.x + n.r, n.y! + n.r)
          ctx.arc(n.x, n.y! + n.r, n.r, 0, Math.PI, true)
          ctx.closePath()
        } else ctx.arc(n.x, n.y!, n.r, 0, Math.PI * 2)
        if (n.type === 'Island') {
          ctx.fillStyle = INK.paper
          ctx.fill()
          ctx.lineWidth = 4
          ctx.strokeStyle = n.color
          ctx.stroke()
        } else {
          ctx.fill()
          if (n.type === 'Idea') {
            ctx.lineWidth = 1.5
            ctx.strokeStyle = '#6D4AFF'
            ctx.beginPath()
            ctx.arc(n.x, n.y!, n.r + 4, 0, Math.PI * 2)
            ctx.stroke()
          }
          if (n.type === 'Ad' && (n.props.status === 'dead' || n.props.status === 'vetoed')) {
            ctx.fillStyle = INK.veil
            ctx.fill()
          }
        }
        if (n.level === 2 && !focus) {
          ctx.globalAlpha = 0.9
          ctx.lineWidth = 1.6 / Math.sqrt(t.k)
          ctx.strokeStyle = INK.ink
          ctx.beginPath()
          ctx.arc(n.x, n.y!, n.r + 2.5, 0, Math.PI * 2)
          ctx.stroke()
        }
        if (n.id === sel || n === hover) {
          ctx.globalAlpha = 1
          ctx.lineWidth = 2.5 / t.k
          ctx.strokeStyle = '#F2A33A'
          ctx.beginPath()
          ctx.arc(n.x, n.y!, n.r + 5, 0, Math.PI * 2)
          ctx.stroke()
        }
      }

      // labels (big nodes, hovered, selected) — constant screen size
      ctx.textAlign = 'center'
      ctx.textBaseline = 'top'
      for (const n of ns) {
        if (hid.has(n.type) || n.x == null) continue
        const big = n.r >= LABEL_R
        const show = n === hover || n.id === sel || (big && (!focus || nbr.has(n.id))) || (focus && nbr.has(n.id) && t.k > 1.6)
        if (!show) continue
        const fs = (n === hover || n.id === sel ? 15 : n.type === 'Island' || n.type === 'Idea' ? 14 : 12) / t.k
        ctx.font = `${n.type === 'Idea' || n.type === 'Island' ? 'italic 600' : '500'} ${fs}px ${n.type === 'Idea' ? "Newsreader, Georgia, serif" : 'Inter, system-ui, sans-serif'}`
        let text = n.label || n.id
        const max = n === hover || n.id === sel ? 60 : 28
        if (text.length > max) text = text.slice(0, max - 1) + '…'
        ctx.globalAlpha = n === hover || n.id === sel ? 1 : Math.max(0.55, alphaOf(n))
        ctx.lineWidth = 3.5 / t.k
        ctx.strokeStyle = INK.halo
        ctx.strokeText(text, n.x, n.y! + n.r + 4 / t.k + (n.type === 'Idea' ? 4 : 0))
        ctx.fillStyle = n.type === 'Lesson' || n.type === 'Island' ? n.color : INK.ink
        ctx.fillText(text, n.x, n.y! + n.r + 4 / t.k + (n.type === 'Idea' ? 4 : 0))
      }
      ctx.globalAlpha = 1
    }
    drawRef.current = draw

    // gentle flow animation on LEARNED / USED_LESSON edges (~30 fps, paused when hidden)
    let raf = 0
    let last = 0
    const loop = (ts: number) => {
      raf = requestAnimationFrame(loop)
      if (document.hidden || ts - last < 33) return
      last = ts
      dashOffset = (dashOffset + 0.6) % 1000
      draw()
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [])

  // ---- size + zoom + drag + pointer (once)
  useEffect(() => {
    const wrap = wrapRef.current!
    const canvas = canvasRef.current!
    const resize = () => {
      const r = wrap.getBoundingClientRect()
      const w = Math.max(200, r.width), h = Math.max(200, r.height)
      sizeRef.current = { w, h }
      const dpr = window.devicePixelRatio || 1
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      canvas.style.width = `${w}px`
      canvas.style.height = `${h}px`
      drawRef.current()
    }
    const ro = new ResizeObserver(resize)
    ro.observe(wrap)
    resize()

    const find = (px: number, py: number): SimNode | null => {
      const t = tRef.current
      const [x, y] = t.invert([px, py])
      const hid = viewRef.current.hiddenTypes
      let best: SimNode | null = null
      let bd = Infinity
      for (const n of dataRef.current.nodes) {
        if (hid.has(n.type) || n.x == null) continue
        const d = Math.hypot(n.x - x, n.y! - y)
        const hit = n.r + 4 / t.k
        if (d < hit && d < bd) {
          bd = d
          best = n
        }
      }
      return best
    }

    const sel = d3.select(canvas)
    const drag = d3
      .drag<HTMLCanvasElement, unknown, SimNode | undefined>()
      .subject((ev) => find(ev.x, ev.y) ?? undefined)
      .on('start', (ev) => {
        const n = ev.subject as SimNode
        if (!ev.active) simRef.current?.alphaTarget(0.25).restart()
        n.fx = n.x
        n.fy = n.y
      })
      .on('drag', (ev) => {
        const n = ev.subject as SimNode
        const [x, y] = tRef.current.invert([ev.x, ev.y])
        n.fx = x
        n.fy = y
        setTip(null)
      })
      .on('end', (ev) => {
        const n = ev.subject as SimNode
        if (!ev.active) simRef.current?.alphaTarget(0)
        n.fx = null
        n.fy = null
      })
    const zoom = d3
      .zoom<HTMLCanvasElement, unknown>()
      .scaleExtent([0.15, 6])
      .on('zoom', (ev) => {
        tRef.current = ev.transform
        setTip(null)
        drawRef.current()
      })
    zoomRef.current = zoom
    sel.call(drag).call(zoom).on('dblclick.zoom', null)

    const onMove = (e: PointerEvent) => {
      const r = canvas.getBoundingClientRect()
      const n = find(e.clientX - r.left, e.clientY - r.top)
      if (n !== hoverRef.current) {
        hoverRef.current = n
        canvas.style.cursor = n ? 'pointer' : 'grab'
        drawRef.current()
      }
      setTip(n ? { x: e.clientX - r.left, y: e.clientY - r.top, n } : null)
    }
    const onLeave = () => {
      hoverRef.current = null
      setTip(null)
      drawRef.current()
    }
    const onClick = (e: MouseEvent) => {
      const r = canvas.getBoundingClientRect()
      const n = find(e.clientX - r.left, e.clientY - r.top)
      onSelectRef.current(n ? n.id : null)
    }
    canvas.addEventListener('pointermove', onMove)
    canvas.addEventListener('pointerleave', onLeave)
    canvas.addEventListener('click', onClick)
    return () => {
      ro.disconnect()
      canvas.removeEventListener('pointermove', onMove)
      canvas.removeEventListener('pointerleave', onLeave)
      canvas.removeEventListener('click', onClick)
      sel.on('.drag', null).on('.zoom', null)
    }
  }, [])

  const fit = (animate = true) => {
    const ns = dataRef.current.nodes.filter((n) => !viewRef.current.hiddenTypes.has(n.type) && n.x != null)
    const canvas = canvasRef.current
    if (!ns.length || !canvas || !zoomRef.current) return
    const [x0, x1] = d3.extent(ns, (n) => n.x!) as [number, number]
    const [y0, y1] = d3.extent(ns, (n) => n.y!) as [number, number]
    const { w, h } = sizeRef.current
    // room for labels at the sides and the edge legend / cypher box at the bottom
    const padX = 110, padTop = 40, padBottom = 90
    const k = Math.max(0.15, Math.min(2.2, Math.min((w - padX * 2) / Math.max(1, x1 - x0), (h - padTop - padBottom) / Math.max(1, y1 - y0))))
    const cy = padTop + (h - padTop - padBottom) / 2
    const t = d3.zoomIdentity.translate(w / 2 - (k * (x0 + x1)) / 2, cy - (k * (y0 + y1)) / 2).scale(k)
    const s = d3.select(canvas)
    if (animate) s.transition().duration(650).call(zoomRef.current.transform, t)
    else s.call(zoomRef.current.transform, t)
  }
  const fitRef = useRef(fit)
  fitRef.current = fit

  // ---- (re)build the simulation when the data changes; keep known positions so the graph "grows"
  useEffect(() => {
    const prev = posRef.current
    for (const n of dataRef.current.nodes) if (n.x != null) prev.set(n.id, { x: n.x, y: n.y! })
    const byId = new Map<string, SimNode>()
    const own = new Set(nodes.filter((n) => ownedBy(n, runId)).map((n) => n.id))
    const related = new Set<string>()
    for (const e of edges) {
      if (own.has(e.source)) related.add(e.target)
      if (own.has(e.target)) related.add(e.source)
    }
    const anyOwn = own.size > 0
    const sns: SimNode[] = nodes.map((n) => {
      const p = prev.get(n.id)
      const s: SimNode = {
        ...n,
        r: nodeRadius(n),
        color: nodeColor(n),
        level: !anyOwn ? -1 : own.has(n.id) ? 2 : related.has(n.id) ? 1 : 0,
        x: p?.x,
        y: p?.y,
      }
      byId.set(n.id, s)
      return s
    })
    const links: SimLink[] = []
    for (const e of edges) {
      const s = byId.get(e.source), t = byId.get(e.target)
      if (s && t && s !== t) links.push({ source: s, target: t, type: e.type, would: e.type === 'REACTED_TO' && e.props?.would != null ? String(e.props.would) : undefined })
    }
    // new nodes start next to a known neighbour (or near the centre)
    let fresh = 0
    for (const n of sns) {
      if (n.x != null) continue
      fresh++
      const l = links.find((l) => (l.source === n && l.target.x != null) || (l.target === n && l.source.x != null))
      const o = l ? (l.source === n ? l.target : l.source) : null
      const a = Math.random() * Math.PI * 2
      n.x = (o?.x ?? 0) + Math.cos(a) * (o ? 25 : 200 * Math.random())
      n.y = (o?.y ?? 0) + Math.sin(a) * (o ? 25 : 200 * Math.random())
    }
    dataRef.current = { nodes: sns, links }
    simRef.current?.stop()
    const dist: Record<string, number> = { EXPLORES: 110, LEARNED: 80, USED_LESSON: 120, PARENT_OF: 40, HAS_GENE: 80, ON_ISLAND: 160, ABOUT: 150, RESEARCHED: 100, BRED: 70, CITES: 45 }
    const strength: Record<string, number> = { ON_ISLAND: 0.04, ABOUT: 0.06, HAS_GENE: 0.08, RESEARCHED: 0.05, ACTIVE_IN: 0.05 }
    const sim = d3
      .forceSimulation<SimNode, SimLink>(sns)
      .force(
        'link',
        d3
          .forceLink<SimNode, SimLink>(links)
          .id((d) => d.id)
          .distance((l) => dist[l.type] ?? 60)
          .strength((l) => strength[l.type] ?? 0.35),
      )
      .force('charge', d3.forceManyBody<SimNode>().strength((d) => -45 - d.r * 14).distanceMax(700))
      .force('collide', d3.forceCollide<SimNode>().radius((d) => d.r + 2.5))
      .force('x', d3.forceX<SimNode>(0).strength(0.03))
      .force('y', d3.forceY<SimNode>(0).strength(0.05))
      .alpha(fresh === sns.length ? 1 : fresh > 0 ? 0.5 : 0.15)
      .alphaDecay(0.03)
      .on('tick', () => {
        drawRef.current()
        // fit once the bloom has mostly settled (before the last slow ticks)
        if (!fittedRef.current && sim.alpha() < 0.12) {
          fittedRef.current = true
          fitRef.current()
        }
      })
      .on('end', () => {
        drawRef.current()
        if (!fittedRef.current) {
          fittedRef.current = true
          fitRef.current()
        }
      })
    simRef.current = sim
    if (fresh === sns.length) {
      // first load: centre the empty camera so the bloom is visible from frame one
      fittedRef.current = false
      const { w, h } = sizeRef.current
      const c = canvasRef.current
      if (c && zoomRef.current) d3.select(c).call(zoomRef.current.transform, d3.zoomIdentity.translate(w / 2, h / 2).scale(0.75))
    }
    return () => {
      sim.stop()
    }
  }, [nodes, edges, runId])

  useEffect(() => drawRef.current(), [hiddenTypes, selectedId])
  useEffect(() => {
    if (fitKey) fitRef.current()
  }, [fitKey])

  return (
    <div className="fg-wrap" ref={wrapRef}>
      <canvas ref={canvasRef} />
      {tip && (
        <div className="fg-tip" style={{ left: tip.x + 14, top: tip.y + 10 }}>
          <span className="fg-tip-type" style={{ color: tip.n.color }}>
            {tip.n.type}
          </span>
          <span>{tip.n.label || tip.n.id}</span>
        </div>
      )}
    </div>
  )
}
