import { useState } from 'react'
import { useRun } from '../state/context'
import { adsOfGen, islandsOf } from '../state/reducer'
import { AdCard, FeedTicker, SourceBadge } from '../components/bits'
import { ISLAND_SUBTITLE, islandColor } from '../theme'
import { SOURCE_LABELS, primaryFitness } from '../types'
import { dot2, numberWord } from '../components/dna'
import { JevFallbackNotices, weightCaption } from '../components/jev'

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
        <div className="col" style={{ gap: '0.3rem' }}>
          <span className="mono-meta">
            Generation {viewGen} · {gen?.status === 'committed' ? 'committed to the gene bank' : state.phase}
          </span>
          <h1 className="sentence">
            {ads.length ? `${numberWord(ads.length)} ads on the wall. ${numberWord(ads.filter((a) => a.status === 'alive' || a.status === 'rescued').length)} still breathing.` : 'The wall is waiting for its first generation.'}
          </h1>
        </div>
        <span className="spacer" />
        <div className="gen-timeline">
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
              <div className="island-head" style={{ ['--ic' as string]: islandColor(isl) }}>
                <h2>{isl}</h2>
                <span className="small faint serif" style={{ fontStyle: 'italic' }}>
                  {ISLAND_SUBTITLE[isl] ?? 'island'}
                </span>
                <span className="spacer" />
                <span className="small muted">
                  {alive.length}/{list.length} alive · best {dot2(best)}
                </span>
              </div>
              {j && (
                <div className="tiny">
                  <SourceBadge kind={j.judge_kind} label={j.judge} /> {j.fallback_used && <span className="pill warn">fallback</span>}
                </div>
              )}
              {list.some((a) => 'jev' in a.fitness) && (
                <div className="tiny row wrap" style={{ gap: '0.5rem' }}>
                  <SourceBadge kind="jev" label={SOURCE_LABELS.jev} />
                  <span className="mono-meta">{weightCaption(state.settings.jev_weight ?? 0.5).toLowerCase()}</span>
                </div>
              )}
              <JevFallbackNotices island={isl} generation={viewGen} />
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
