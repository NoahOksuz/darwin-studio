import { describe, expect, it } from 'vitest'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import fixture from '../dev/fixture.jsonl?raw'
import type { Event } from '../types'
import { reduceAll } from '../state/reducer'
import { RunContext, type RunCtx } from '../state/context'
import { WallScreen } from './WallScreen'
import { ResearchScreen } from './ResearchScreen'
import { TreeScreen } from './TreeScreen'
import { IslandsScreen } from './IslandsScreen'
import { GraveyardScreen } from './GraveyardScreen'
import { FinalsScreen } from './FinalsScreen'
import { WinnerScreen } from './WinnerScreen'
import { BreederPanel } from '../components/BreederPanel'
import { AdModal } from '../components/AdModal'

const events: Event[] = fixture.split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l))

function render(node: React.ReactNode, upto = events.length) {
  const state = reduceAll(events.slice(0, upto))
  const ctx: RunCtx = {
    runId: state.id, mode: 'replay', readOnly: false, speed: 5, state, basePath: '/dev',
    selectedAdId: Object.keys(state.ads)[0] ?? null, selectAd: () => {}, openAd: () => {}, navigateToRun: () => {},
  }
  return renderToString(
    <MemoryRouter>
      <RunContext.Provider value={ctx}>{node}</RunContext.Provider>
    </MemoryRouter>,
  )
}

describe('screens render from fixture state', () => {
  for (const upto of [1, 12, 40, 60, 120, events.length]) {
    it(`renders all screens after ${upto} events`, () => {
      for (const el of [<ResearchScreen />, <WallScreen />, <TreeScreen />, <IslandsScreen />, <GraveyardScreen />, <FinalsScreen />, <WinnerScreen />, <BreederPanel />]) {
        expect(render(el, upto).length).toBeGreaterThan(50)
      }
    })
  }
  it('finals never fakes brox', () => {
    const html = render(<FinalsScreen />)
    expect(html).toContain('awaiting brox import')
    expect(html).toContain('Simulated crowd (MiroFish or LLM panel)')
  })
  it('research screen shows provider label, struck finding and derived brief', () => {
    const html = render(<ResearchScreen />)
    expect(html).toContain('Synthetic sample (offline)')
    expect(html).toContain('Derived brief')
    expect(html).toContain('dropped')
  })
  it('ad modal shows what inspired a seeded ad', () => {
    const s = reduceAll(events)
    const id = Object.values(s.ads).find((a) => a.generation === 0)!.id
    expect(render(<AdModal adId={id} onClose={() => {}} />)).toContain('Inspired by')
  })
  it('ad modal renders for every ad', () => {
    const s = reduceAll(events)
    for (const id of Object.keys(s.ads)) expect(render(<AdModal adId={id} onClose={() => {}} />)).toContain(s.ads[id].species_name)
  })
})
