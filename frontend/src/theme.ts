// Island palette — used consistently on every screen.
export const ISLAND_COLORS: Record<string, string> = {
  UK: '#4fbf9f', // lichen teal
  Japan: '#ef6f6c', // vermilion
  US: '#6c9cf0', // cobalt
}
const EXTRA = ['#c99bea', '#d9c27a', '#8fd06a', '#f09a5c']

export function islandColor(island: string | null | undefined): string {
  if (!island) return '#a89f8c'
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
