// Island palette — used consistently on every screen.
export const ISLAND_COLORS: Record<string, string> = {
  UK: '#7B5CF5', // violet, a step off the accent
  Japan: '#E0607E', // rose
  US: '#1E9A8C', // teal
}
const EXTRA = ['#B07AE0', '#C98A2E', '#5E8E3E', '#D97A4A']

export function islandColor(island: string | null | undefined): string {
  if (!island) return '#9A93A8'
  if (ISLAND_COLORS[island]) return ISLAND_COLORS[island]
  let h = 0
  for (const c of island) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return EXTRA[h % EXTRA.length]
}

export const ISLAND_SUBTITLE: Record<string, string> = {
  UK: 'The British Isles',
  Japan: 'The Japanese Archipelago',
  US: 'The American Mainland',
}

export const GENE_LABEL: Record<string, string> = {
  hook: 'Hook',
  angle: 'Angle',
  emotion: 'Emotion',
  format: 'Format',
  visual_motif: 'Visual motif',
  claim: 'Claim',
  cta: 'CTA',
  audience_lens: 'Audience lens',
}

export const KILLER_LABEL: Record<string, string> = {
  predator_brand: 'Brand-safety predator',
  predator_truth: 'Truth predator',
  selection: 'Natural selection',
  human_veto: 'The breeder',
}

export const ORIGIN_LABEL: Record<string, string> = {
  seed: 'seeded',
  crossover: 'crossover',
  mutation: 'mutant',
  elite: 'elite',
  migrant: 'migrant',
}

export const fmtUsd = (x: number) => (x < 1 ? `$${x.toFixed(3)}` : `$${x.toFixed(2)}`)
export const fmtPct = (x: number | undefined | null) => (x == null ? '—' : `${Math.round(x * 100)}`)
