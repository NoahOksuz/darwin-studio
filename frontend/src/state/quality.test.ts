import { describe, expect, it } from 'vitest'
import type { Ad, Reaction } from '../types'
import { adQuality, crowdRating, qualityByGeneration } from './quality'

const ad = (id: string, gen: number, fitness: Record<string, number>, extra: Partial<Ad> = {}): Ad =>
  ({ id, generation: gen, island: 'UK', parents: [], fitness, status: 'alive', assets: [], ...extra }) as unknown as Ad
const rx = (rating: number): Reaction[] => [
  { ad_id: 'x', judge: 'panel', judge_kind: 'local_crowd', score: 0.5, metrics: { rating }, simulated: true },
]

describe('quality helper', () => {
  it('blends absolute crowd rating and Jev, with fallbacks', () => {
    expect(crowdRating(rx(0.6))).toBe(0.6)
    expect(adQuality(ad('a', 0, { jev: 0.8, ensemble: 0.1 }), rx(0.6))).toBeCloseTo(0.7)
    expect(adQuality(ad('a', 0, { jev: 0.8 }), [])).toBeCloseTo(0.8)
    expect(adQuality(ad('a', 0, { local_crowd: 0.3 }), rx(0.4))).toBeCloseTo(0.4)
    expect(adQuality(ad('a', 0, { ensemble: 0.55 }), undefined)).toBeCloseTo(0.55)
    expect(adQuality(ad('a', 0, { jev: 0.8, ensemble: 0.1 }), rx(0.6), 'ensemble')).toBeCloseTo(0.1)
    expect(adQuality(ad('a', 0, {}), undefined)).toBeNull()
  })

  it('aggregates per generation on 0..100 and skips predator kills', () => {
    const ads = {
      a: ad('a', 0, { jev: 0.4 }),
      b: ad('b', 0, { jev: 0.6 }),
      k: ad('k', 0, { jev: 1 }, { killed_by: 'predator_truth', status: 'dead' }),
      c: ad('c', 1, { jev: 0.9 }),
    }
    const pts = qualityByGeneration(
      [{ index: 0, ad_ids: ['a', 'b', 'k'] }, { index: 1, ad_ids: ['c'] }],
      ads,
      {},
      ['UK'],
    )
    expect(pts.map((p) => [p.gen, Math.round(p.best), Math.round(p.mean), p.n])).toEqual([
      [0, 60, 50, 2],
      [1, 90, 90, 1],
    ])
  })
})
