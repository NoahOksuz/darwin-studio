import { useState } from 'react'
import { useRun } from '../state/context'
import { adsOfGen, islandsOf } from '../state/reducer'
import { AdCard, FeedTicker, SourceBadge } from '../components/bits'
import { ISLAND_SUBTITLE, islandColor } from '../theme'
import { primaryFitness } from '../types'

export function WallScreen() {
  const { state } = useRun()
  const [pinned, setPinned] = useState<number | null>(null)
  const gens = state.generations.map((g) => g.index)
  const viewGen = pinned ?? Math.max(0, state.current_generation)
  const gen = state.generations.find((g) => g.index === viewGen)
  const ads = adsOfGen(state, viewGen)
  const islands = islandsOf(state)
  const judging = state.judging[viewGen] ?? {}

  if (state.eventCount === 0)
    return <div className="empty">Waiting for the first event… the primordial soup is warming up.</div>

  return (
    <div className="wall">
      <div className="row wrap" style={{ gap: '1rem' }}>
        <h1 style={{ fontSize: '2.2rem' }}>Generation {viewGen}</h1>
        <span className="phase">{gen?.status === 'committed' ? 'committed to the gene bank' : state.phase}</span>
        <span className="spacer" />
        <div className="gen-timeline">
          <span className="caps muted">Timeline</span>
          {gens.map((g) => (
            <button key={g} className={'sm' + (g === viewGen ? ' on' : '')} onClick={() => setPinned(g)}>
              Gen {g}
            </button>
          ))}
          <button className={'sm' + (pinned === null ? ' on' : '')} onClick={() => setPinned(null)} title="follow the live generation">
            Follow
          </button>
        </div>
      </div>

      <div className="wall-cols" style={{ gridTemplateColumns: `repeat(${islands.length}, minmax(0, 1fr))` }}>
        {islands.map((isl) => {
          const list = ads.filter((a) => a.island === isl)
          const alive = list.filter((a) => a.status === 'alive' || a.status === 'rescued')
          const best = alive.length ? Math.max(...alive.map(primaryFitness)) : 0
          const j = judging[isl]
          return (
            <div className="island-col" key={isl}>
              <div className="island-head" style={{ borderColor: islandColor(isl) }}>
                <h2 style={{ color: islandColor(isl) }}>{isl}</h2>
                <span className="small faint serif" style={{ fontStyle: 'italic' }}>
                  {ISLAND_SUBTITLE[isl] ?? 'island'}
                </span>
                <span className="spacer" />
                <span className="small muted">
                  {alive.length}/{list.length} alive · best {Math.round(best * 100)}
                </span>
              </div>
              {j && (
                <div className="tiny">
                  <SourceBadge kind={j.judge_kind} label={j.judge} /> {j.fallback_used && <span className="pill warn">fallback</span>}
                </div>
              )}
              <div className="cards">
                {list.map((ad) => (
                  <AdCard key={ad.id} ad={ad} />
                ))}
              </div>
            </div>
          )
        })}
      </div>
      <FeedTicker />
    </div>
  )
}
