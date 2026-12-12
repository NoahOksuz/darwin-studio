import type { Ad, Reaction } from '../types'

/** Which per-ad value the "Quality by generation" chart plots. */
export type QualityMode = 'quality' | 'jev' | 'rating' | 'ensemble'

export const QUALITY_MODES: { key: QualityMode; label: string }[] = [
  { key: 'quality', label: 'Quality' },
  { key: 'jev', label: 'Jev only' },
  { key: 'rating', label: 'Crowd rating only' },
  { key: 'ensemble', label: 'Ensemble (relative)' },
]

/** CONTRACT §12: the crowd's ABSOLUTE panel rating (Reaction.metrics.rating, 0..1), latest live one wins. */
export function crowdRating(reactions: Reaction[] | undefined): number | null {
  const rs = (reactions ?? []).filter((r) => r.importSeq === undefined && typeof r.metrics?.rating === 'number')
  if (!rs.length) return null
  const lc = rs.filter((r) => r.judge_kind === 'local_crowd')
  return (lc.length ? lc : rs).at(-1)!.metrics.rating
}

/** Jev's score, 0..1 (fitness.jev is score/10). */
export function jevScore01(ad: Ad): number | null {
  return typeof ad.fitness.jev === 'number' ? ad.fitness.jev : null
}

function ensemble01(ad: Ad): number | null {
  for (const k of ['ensemble', 'mirofish', 'local_crowd']) if (typeof ad.fitness[k] === 'number') return ad.fitness[k]
  return null
}

/**
 * Absolute quality 0..1: 0.5·crowd rating + 0.5·(Jev/10); falls back to whichever exists, then
 * (legacy runs, no rating and no Jev) to the ensemble/crowd fitness. null = not judged.
 */
export function adQuality(ad: Ad, reactions: Reaction[] | undefined, mode: QualityMode = 'quality'): number | null {
  if (ad.killed_by === 'predator_brand' || ad.killed_by === 'predator_truth') return null
  const rating = crowdRating(reactions)
  const jev = jevScore01(ad)
  if (mode === 'jev') return jev
  if (mode === 'rating') return rating
  if (mode === 'ensemble') return ensemble01(ad)
  if (rating !== null && jev !== null) return 0.5 * rating + 0.5 * jev
  return rating ?? jev ?? ensemble01(ad)
}

export interface QualityPoint {
  island: string
  gen: number
  best: number
  mean: number
  n: number
}

/** Best/mean per island per generation, on 0..100, over judged (non-predator-killed) ads only. */
export function qualityByGeneration(
  generations: { index: number; ad_ids: string[] }[],
  ads: Record<string, Ad>,
  reactions: Record<string, Reaction[]>,
  islands: string[],
  mode: QualityMode = 'quality',
): QualityPoint[] {
  const out: QualityPoint[] = []
  for (const g of [...generations].sort((a, b) => a.index - b.index)) {
    for (const isl of islands) {
      const vals: number[] = []
      for (const id of g.ad_ids) {
        const ad = ads[id]
        if (!ad || ad.island !== isl) continue
        const q = adQuality(ad, reactions[id], mode)
        if (q !== null && Number.isFinite(q)) vals.push(q * 100)
      }
      if (!vals.length) continue
      out.push({
        island: isl,
        gen: g.index,
        best: Math.max(...vals),
        mean: vals.reduce((a, b) => a + b, 0) / vals.length,
        n: vals.length,
      })
    }
  }
  return out
}
