import { describe, expect, it } from 'vitest'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import fixture from '../dev/fixture.jsonl?raw'
import type { Event } from '../types'
import { reduceAll } from '../state/reducer'
import { RunContext, type RunCtx } from '../state/context'
import { WallScreen, wallSummary } from './WallScreen'
import { ResearchScreen } from './ResearchScreen'
import { TreeScreen } from './TreeScreen'
import { IslandsScreen } from './IslandsScreen'
import { GraveyardScreen } from './GraveyardScreen'
import { FinalsScreen } from './FinalsScreen'
import { WinnerScreen } from './WinnerScreen'
import { GenebankScreen } from './GenebankScreen'
import { CrowdScreen } from './CrowdScreen'
import graphFixture from '../dev/graphFixture.json'
import { NODE_TYPES } from '../components/ForceGraph'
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
      for (const el of [<ResearchScreen />, <WallScreen />, <TreeScreen />, <IslandsScreen />, <GraveyardScreen />, <FinalsScreen />, <WinnerScreen />, <GenebankScreen />, <CrowdScreen />, <BreederPanel />]) {
        expect(render(el, upto).length).toBeGreaterThan(50)
      }
    })
  }
  it('crowd tab keeps the honesty label; Jev shows on research, finals and winner', () => {
    const crowd = render(<CrowdScreen />)
    expect(crowd).toContain('Not real people')
    expect(crowd).toContain('twins per market')
    expect(render(<ResearchScreen />)).toContain('Jev on feasibility')
    const fin = render(<FinalsScreen />)
    expect(fin).toContain('Jev score')
    expect(fin).toContain('would buy')
    expect(render(<WinnerScreen />)).toMatch(/Jev&#x27;s verdict|The crowd&#x27;s verdict/)
    expect(render(<WallScreen />)).toContain('Ensemble (crowd + Jev)')
  })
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
  it('cross-idea memory shows up on research, ad modal, wall and winner', () => {
    const s = reduceAll(events)
    expect(render(<ResearchScreen />)).toContain('Learned from earlier runs')
    expect(render(<ResearchScreen />)).toContain('simulated-crowd evidence')
    const used = Object.values(s.ads).find((a) => (a.lessons_used ?? []).length > 0)!
    expect(render(<AdModal adId={used.id} onClose={() => {}} />)).toContain('Lessons used')
    expect(render(<WinnerScreen />)).toContain('What this run taught the studio')
    expect(render(<WallScreen />, 140)).toContain('🧬')
    expect(render(<GenebankScreen />)).toContain('The gene bank')
  })
  it('graph fixture covers every node type with valid edges', () => {
    const g = graphFixture as unknown as { nodes: { id: string; type: string }[]; edges: { source: string; target: string }[] }
    const ids = new Set(g.nodes.map((n) => n.id))
    for (const t of NODE_TYPES) expect(g.nodes.some((n) => n.type === t)).toBe(true)
    for (const e of g.edges) expect(ids.has(e.source) && ids.has(e.target)).toBe(true)
    expect(g.nodes.length).toBeGreaterThan(100)
  })
})

describe('wall headline (per-generation summary)', () => {
  const mk = (n: number, status: string, killed_by: string | null = null) => Array.from({ length: n }, () => ({ status, killed_by }))
  it('before selection: awaiting the breeder', () => {
    const ads = [...mk(6, 'dead', 'predator_truth'), ...mk(24, 'alive')]
    expect(wallSummary(ads, false)).toBe("30 bred. Six killed by predators, 24 awaiting the breeder's call.")
  })
  it('after selection: outcompeted + chosen', () => {
    const ads = [...mk(4, 'dead', 'predator_brand'), ...mk(2, 'dead', 'predator_truth'), ...mk(12, 'dead', 'selection'), ...mk(11, 'alive'), ...mk(1, 'rescued')]
    expect(wallSummary(ads, true)).toBe('30 bred. Six killed by predators, twelve outcompeted, twelve chosen to breed.')
  })
})
