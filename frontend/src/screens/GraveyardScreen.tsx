import { useRun } from '../state/context'
import { isDeadish } from '../state/reducer'
import { KILLER_LABEL, islandColor } from '../theme'
import type { Ad } from '../types'

const ORDER: Record<string, number> = { predator_truth: 0, predator_brand: 0, human_veto: 1, selection: 2 }

const EPITAPH: Record<string, string[]> = {
  predator_truth: ['It made one promise too many.', 'Died of an unverifiable claim.', 'Fact-checked to death.'],
  predator_brand: ['Said the quiet part out loud.', 'Brand guidelines were not a suggestion.', 'Off-tone, off-brand, off the wall.'],
  selection: ['Perfectly fine. Fatally forgettable.', 'Outbred by its cousins.', 'The crowd scrolled past.'],
  human_veto: ['The breeder said no.', 'Struck from the studbook.', 'Lineage ended by decree.'],
}

function epitaph(ad: Ad) {
  const list = EPITAPH[ad.killed_by ?? 'selection'] ?? EPITAPH.selection
  let h = 0
  for (const c of ad.id) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return list[h % list.length]
}

export function GraveyardScreen() {
  const { state, openAd } = useRun()
  const dead = Object.values(state.ads)
    .filter(isDeadish)
    .map((ad) => ({ ad, life: (state.diedSeq[ad.id] ?? 1e9) - (state.bornSeq[ad.id] ?? 0) }))
    .sort((x, y) => (ORDER[x.ad.killed_by ?? 'selection'] ?? 3) - (ORDER[y.ad.killed_by ?? 'selection'] ?? 3) || x.life - y.life)

  const counts: Record<string, number> = {}
  for (const { ad } of dead) counts[ad.killed_by ?? 'selection'] = (counts[ad.killed_by ?? 'selection'] ?? 0) + 1

  return (
    <div className="col" style={{ gap: '1rem' }}>
      <div className="row wrap" style={{ alignItems: 'baseline', gap: '1rem' }}>
        <h1 style={{ fontSize: '2.2rem' }}>The Graveyard</h1>
        <span className="muted serif" style={{ fontStyle: 'italic', fontSize: '1.2rem' }}>
          Hall of extinct species — fastest deaths first. Every bad ad here never reached a human.
        </span>
        <span className="spacer" />
        {Object.entries(counts).map(([k, n]) => (
          <span key={k} className="pill bad">
            {KILLER_LABEL[k] ?? k}: {n}
          </span>
        ))}
      </div>
      {dead.length === 0 && <div className="empty">No casualties yet. Nature is patient.</div>}
      <div className="grave-grid">
        {dead.map(({ ad }) => (
          <div key={ad.id} className="grave" onClick={() => openAd(ad.id)}>
            <div className="rip">R · I · P</div>
            <div className="species" style={{ fontSize: '1.35rem', color: islandColor(ad.island), margin: '0.3rem 0' }}>
              {ad.species_name}
            </div>
            <div className="tiny faint">
              {ad.island} · born gen {ad.generation} · {ad.origin}
            </div>
            <div style={{ fontWeight: 700, margin: '0.6rem 0', fontSize: '0.95rem' }}>“{ad.headline}”</div>
            <div className="plaque" style={{ textAlign: 'left' }}>
              <div className="caps" style={{ color: '#c9a95a' }}>
                Taken by: {KILLER_LABEL[ad.killed_by ?? 'selection'] ?? ad.killed_by}
              </div>
              <div className="small" style={{ marginTop: '0.2rem' }}>
                {ad.cause_of_death ?? 'cause unrecorded'}
              </div>
            </div>
            <div className="small muted serif" style={{ fontStyle: 'italic', marginTop: '0.6rem' }}>
              {epitaph(ad)}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
