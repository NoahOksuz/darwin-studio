import { useMemo, useState } from 'react'
import { geoNaturalEarth1, geoPath, geoCentroid } from 'd3'
import { feature } from 'topojson-client'
import type { Topology, GeometryCollection } from 'topojson-specification'
import type { Feature, FeatureCollection, Geometry } from 'geojson'
import world from 'world-atlas/countries-110m.json'
import { islandColor } from '../theme'
import './IslandMap.css'

/** ISO 3166 numeric ids used by world-atlas */
const ISLAND_ID: Record<string, string> = { UK: '826', US: '840', Japan: '392' }
/** label anchor overrides (lon, lat) so pins sit on the main landmass */
const ANCHOR: Record<string, [number, number]> = { UK: [-2, 53.5], US: [-98, 39], Japan: [138.5, 36.5] }

export interface IslandPin {
  island: string
  best: number | null
  count: number
}
export interface Migration {
  from: string
  to: string
}

const W = 960
const H = 500

export function IslandMap({ pins, migrations, onSelect }: { pins: IslandPin[]; migrations: Migration[]; onSelect: (island: string) => void }) {
  const [hover, setHover] = useState<string | null>(null)
  const { countries, path, projection } = useMemo(() => {
    const topo = world as unknown as Topology<{ countries: GeometryCollection }>
    const fc = feature(topo, topo.objects.countries) as unknown as FeatureCollection<Geometry, { name: string }>
    const features = fc.features.filter((f) => f.properties?.name !== 'Antarctica')
    const projection = geoNaturalEarth1().fitExtent(
      [
        [8, 8],
        [W - 8, H - 8],
      ],
      { type: 'FeatureCollection', features } as FeatureCollection,
    )
    return { countries: features, path: geoPath(projection), projection }
  }, [])

  const byId = new Map<string, string>()
  for (const p of pins) if (ISLAND_ID[p.island]) byId.set(ISLAND_ID[p.island], p.island)

  const pt = (island: string): [number, number] | null => {
    const a = ANCHOR[island]
    if (a) return projection(a)
    const f = countries.find((c) => String(c.id) === ISLAND_ID[island])
    return f ? projection(geoCentroid(f as Feature)) : null
  }

  const arcs = migrations
    .map((m, i) => {
      const a = pt(m.from)
      const b = pt(m.to)
      if (!a || !b) return null
      const mx = (a[0] + b[0]) / 2
      const my = (a[1] + b[1]) / 2 - Math.abs(b[0] - a[0]) * 0.25 - 30
      return { key: `${m.from}-${m.to}-${i}`, d: `M${a[0]},${a[1]} Q${mx},${my} ${b[0]},${b[1]}`, color: islandColor(m.from) }
    })
    .filter(Boolean) as { key: string; d: string; color: string }[]

  return (
    <svg className="island-map" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="World map of islands">
      <g className="im-land">
        {countries.map((f, i) => {
          const isl = byId.get(String(f.id))
          if (isl) return null
          return <path key={i} d={path(f) ?? undefined} />
        })}
      </g>
      <g>
        {countries.map((f, i) => {
          const isl = byId.get(String(f.id))
          if (!isl) return null
          const c = islandColor(isl)
          return (
            <path
              key={i}
              className={'im-island' + (hover === isl ? ' hot' : '')}
              d={path(f) ?? undefined}
              style={{ ['--ic' as string]: c }}
              onMouseEnter={() => setHover(isl)}
              onMouseLeave={() => setHover(null)}
              onClick={() => onSelect(isl)}
            />
          )
        })}
      </g>
      <g className="im-arcs">
        {arcs.map((a) => (
          <path key={a.key} d={a.d} stroke={a.color} />
        ))}
      </g>
      <g>
        {pins.map((p) => {
          const xy = pt(p.island)
          if (!xy) return null
          const c = islandColor(p.island)
          const left = xy[0] > W - 200
          return (
            <g
              key={p.island}
              className={'im-pin' + (hover === p.island ? ' hot' : '')}
              transform={`translate(${xy[0]},${xy[1]})`}
              onMouseEnter={() => setHover(p.island)}
              onMouseLeave={() => setHover(null)}
              onClick={() => onSelect(p.island)}
            >
              <circle r={5} fill={c} stroke="var(--im-bg)" strokeWidth={1.5} />
              <g transform={`translate(${left ? -14 : 14},-4)`} textAnchor={left ? 'end' : 'start'}>
                <text className="im-name" fill={c}>
                  {p.island}
                </text>
                <text className="im-meta" y={16}>
                  {p.best != null ? `best ${p.best.toFixed(2)}` : 'no scores yet'} · {p.count} ads
                </text>
              </g>
            </g>
          )
        })}
      </g>
    </svg>
  )
}
