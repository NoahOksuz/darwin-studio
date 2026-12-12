import { useMemo, useState } from 'react'
import * as d3 from 'd3'
import { Link } from 'react-router-dom'
import { useRun } from '../state/context'
import { islandsOf, type RunState } from '../state/reducer'
import { KILLER_LABEL, ORIGIN_LABEL, islandColor } from '../theme'
import { primaryFitness, primaryFitnessKind, type Ad } from '../types'
import { CrowdHelix, HelixLink, dot2, numberWord, type CrowdBucket, type StrandKind } from '../components/dna'
import { SourceBadge } from '../components/bits'
import { JevVerdictPanel, fitnessKeyLabel, fitnessKeyValue } from '../components/jev'
import { QUALITY_MODES, qualityByGeneration, type QualityMode } from '../state/quality'

const PILL_W = 228
const PILL_H = 40
const ROW = 50
const ISL_H = 30
const HEAD = 30

const colWidth = (n: number) => (n <= 2 ? 560 : n === 3 ? 440 : n === 4 ? 360 : 320)
const isDead = (ad: Ad) => ad.status === 'dead' || ad.status === 'vetoed'

/** The surviving lineage: the winner (or the finalists) and every ancestor. */
function lineageSet(state: RunState): Set<string> {
  const roots = state.winnerId ? [state.winnerId] : state.finals.finalist_ids
  const out = new Set<string>()
  const walk = (id: string) => {
    if (out.has(id) || !state.ads[id]) return
    out.add(id)
    state.ads[id].parents.forEach(walk)
  }
  roots.forEach(walk)
  return out
}

function layout(state: RunState) {
  const nG = Math.max(1, ...state.generations.map((g) => g.index + 1))
  const COL = colWidth(nG)
  const islands = islandsOf(state)
  const gens = state.generations.map((g) => g.index)
  const nGen = Math.max(1, ...gens.map((g) => g + 1))
  // each island gets a band as tall as its biggest generation, so islands line up across columns
  const bandRows: Record<string, number> = {}
  for (const isl of islands)
    bandRows[isl] = Math.max(1, ...state.generations.map((g) => g.ad_ids.filter((id) => state.ads[id]?.island === isl).length))
  const bandTop: Record<string, number> = {}
  let y = HEAD
  for (const isl of islands) {
    bandTop[isl] = y
    y += ISL_H + bandRows[isl] * ROW + 14
  }
  const H = y
  const pos: Record<string, { x: number; y: number; ad: Ad }> = {}
  for (const g of state.generations) {
    for (const isl of islands) {
      const ads = g.ad_ids
        .map((id) => state.ads[id])
        .filter((a) => a && a.island === isl)
        .sort((a, b) => Number(isDead(a)) - Number(isDead(b)) || primaryFitness(b) - primaryFitness(a))
      ads.forEach((ad, i) => {
        pos[ad.id] = { x: g.index * COL, y: bandTop[isl] + ISL_H + i * ROW + PILL_H / 2, ad }
      })
    }
  }
  return { COL, islands, nGen, bandTop, bandRows, H, W: (nGen - 1) * COL + PILL_W + 60, pos }
}

export function crowdBuckets(state: RunState, adId: string | null): { buckets: CrowdBucket[]; judge: string | null; kind: string | null } {
  // CONTRACT §10: the persistent twins' votes (would buy / share / ignore) when the run has them
  const tv = adId ? state.twinVotes[adId] : null
  if (tv && tv.buy + tv.share + tv.ignore > 0)
    return {
      buckets: [
        { label: 'would buy', n: tv.buy, tone: 'amber' },
        { label: 'would share', n: tv.share, tone: 'violet' },
        { label: 'ignored', n: tv.ignore, tone: 'grey' },
      ],
      judge: 'Simulated digital twins — AI-synthesised, not real people',
      kind: 'local_crowd',
    }
  const rs = (adId ? state.reactions[adId] : null) ?? []
  const sim = rs.filter((r) => r.judge_kind === 'mirofish' || r.judge_kind === 'local_crowd')
  const use = sim.length ? sim : rs
  const hi = use.filter((r) => r.score >= 0.66).length
  const mid = use.filter((r) => r.score >= 0.4 && r.score < 0.66).length
  const lo = use.length - hi - mid
  return {
    buckets: [
      { label: 'stopped for it', n: hi, tone: 'amber' },
      { label: 'considered it', n: mid, tone: 'violet' },
      { label: 'scrolled past', n: lo, tone: 'grey' },
    ],
    judge: use[0]?.judge ?? null,
    kind: use[0]?.judge_kind ?? null,
  }
}

export function TreeScreen() {
  const { state, openAd, selectAd, selectedAdId, basePath } = useRun()
  const L = useMemo(() => layout(state), [state])
  const [qMode, setQMode] = useState<QualityMode>('quality')
  const S = useMemo(
    () => qualityByGeneration(state.generations, state.ads, state.reactions, islandsOf(state), qMode),
    [state, qMode],
  )
  const lineage = useMemo(() => lineageSet(state), [state])
  const winner = state.winnerId ? state.ads[state.winnerId] : null

  // quality-by-generation chart (0..100)
  const CW = 520
  const CH = 260
  const cm = { l: 40, r: 16, t: 16, b: 30 }
  const cx = d3
    .scaleLinear()
    .domain([0, Math.max(1, L.nGen - 1)])
    .range([cm.l, CW - cm.r])
  const cy = d3
    .scaleLinear()
    .domain([0, 100])
    .range([CH - cm.b, cm.t])
  const line = d3
    .line<{ gen: number; v: number }>()
    .x((d) => cx(d.gen))
    .y((d) => cy(d.v))

  if (state.eventCount === 0) return <div className="empty">No lineage yet.</div>

  const gen0 = state.generations.find((g) => g.index === 0)?.ad_ids.length ?? 0
  const alive = Object.values(state.ads).filter((a) => !isDead(a)).length
  const headline = winner
    ? `${numberWord(gen0)} ideas went in. One carried on the line.`
    : state.finals.finalist_ids.length
      ? `${numberWord(gen0)} ideas went in. ${numberWord(state.finals.finalist_ids.length)} still carry the line.`
      : `${numberWord(gen0)} ideas went in. ${numberWord(alive)} are still breeding.`

  const featured = (selectedAdId && state.ads[selectedAdId]) || winner || null
  const crowd = crowdBuckets(state, winner?.id ?? featured?.id ?? null)
  const lastGen = L.nGen - 1

  const kindOf = (parent: Ad, child: Ad): StrandKind =>
    isDead(child) ? 'out' : lineage.has(child.id) && lineage.has(parent.id) ? 'survivor' : 'advanced'

  return (
    <div className="screen">
      <h1 className="sentence">{headline}</h1>

      <div className="paper treewrap">
        <div className="tree" style={{ width: L.W, height: L.H }}>
          <svg width={L.W} height={L.H} className="tree-links">
            {L.islands.map((isl, i) =>
              i % 2 ? (
                <rect key={isl} x={-12} y={L.bandTop[isl] - 6} width={L.W + 24} height={ISL_H + L.bandRows[isl] * ROW + 6} rx={18} className="band" />
              ) : null,
            )}
            {Object.values(L.pos).flatMap(({ ad, x, y }) =>
              ad.parents
                .filter((p) => L.pos[p])
                .map((p) => (
                  <HelixLink
                    key={ad.id + p}
                    from={[L.pos[p].x + PILL_W, L.pos[p].y]}
                    to={[x, y]}
                    kind={kindOf(L.pos[p].ad, ad)}
                  />
                )),
            )}
          </svg>
          {Array.from({ length: L.nGen }, (_, g) => (
            <span key={g} className={'gen-h' + (g === lastGen && winner ? ' w' : '')} style={{ left: g * L.COL, top: 0 }}>
              Gen {g}
              {g === 0 ? ' · seeded' : g === lastGen && winner ? ' · survivor' : ''}
            </span>
          ))}
          {L.islands.map((isl) => (
            <span key={isl} className="isl-h" style={{ top: L.bandTop[isl] + 2, left: 0 }}>
              <i style={{ background: islandColor(isl) }} />
              {isl}
            </span>
          ))}
          {Object.values(L.pos).map(({ ad, x, y }) => {
            const dead = isDead(ad)
            const top = ad.id === state.winnerId
            const cls = top ? 'top' : dead ? 'dead' : lineage.has(ad.id) ? 'win' : ''
            const kind = primaryFitnessKind(ad)
            const title = `${ad.species_name} — ${ad.headline} (${ad.island}, gen ${ad.generation}, ${ORIGIN_LABEL[ad.origin] ?? ad.origin}) · ${ad.status}${ad.cause_of_death ? ': ' + ad.cause_of_death : ''}`
            return (
              <button
                key={ad.id}
                className={`nd ${cls}${ad.status === 'rescued' ? ' rescued' : ''}${ad.status === 'vetoed' ? ' vetoed' : ''}`}
                style={{ left: x, top: y - (top ? 26 : PILL_H / 2), ['--ic' as string]: islandColor(ad.island) }}
                aria-pressed={selectedAdId === ad.id}
                title={title}
                onClick={() => {
                  selectAd(ad.id)
                  openAd(ad.id)
                }}
              >
                <i className="isl-dot" />
                <span>{ad.species_name}</span>
                <b title={'ensemble' in ad.fitness ? 'ensemble fitness (crowd + Jev)' : 'crowd fitness'}>{kind ? dot2(primaryFitness(ad)) : '—'}</b>
              </button>
            )
          })}
        </div>
      </div>

      <div className="legend">
        <span>
          <i style={{ background: 'var(--amber)' }} />
          Surviving lineage
        </span>
        <span>
          <i style={{ background: 'var(--violet)' }} />
          Second strand
        </span>
        <span>
          <i style={{ background: 'var(--ink)' }} />
          Advanced a generation
        </span>
        <span>
          <i style={{ background: 'var(--grey)' }} />
          Selected out
        </span>
        <span>Scores are the fitness: the ensemble of crowd and Jev where Jev scored, else the simulated crowd. Click an idea for its autopsy.</span>
      </div>

      {featured && (
        <div className="side">
          <h4>
            {featured.species_name} <span className="mono-meta">· {featured.island} · gen {featured.generation}</span>
          </h4>
          <div>
            <b>Headline</b>
            <p>{featured.headline}</p>
          </div>
          <div>
            <b>Research</b>
            <p>
              {(() => {
                const f = state.research?.findings.find((x) => featured.inspired_by.includes(x.id))
                return f ? f.text : featured.inspired_by.length ? `${featured.inspired_by.length} finding(s)` : 'No research cited.'
              })()}
            </p>
          </div>
          <div>
            <b>Predators</b>
            <p>
              {(state.verdicts[featured.id] ?? []).length
                ? (state.verdicts[featured.id] ?? [])
                    .map((v) => `${v.predator === 'predator_brand' ? 'Brand' : 'Truth'}: ${v.verdict}`)
                    .join(' · ')
                : 'Not screened yet.'}
            </p>
          </div>
          <div>
            <b>Scores</b>
            <p className="mono-meta">
              {Object.entries(featured.fitness).length
                ? Object.entries(featured.fitness)
                    .map(([k, v]) => `${fitnessKeyLabel(k).split(' — ')[0].split(' (')[0]} ${fitnessKeyValue(k, v)}`)
                    .join(' · ')
                : 'not yet judged'}
            </p>
          </div>
          <div>
            <b>Fate</b>
            <p>
              {featured.id === state.winnerId
                ? 'Survived every round. The winner.'
                : isDead(featured)
                  ? `${KILLER_LABEL[featured.killed_by ?? 'selection'] ?? 'Selected out'}${featured.cause_of_death ? ': ' + featured.cause_of_death : ''}`
                  : state.finals.finalist_ids.includes(featured.id)
                    ? 'Finalist.'
                    : featured.status === 'rescued'
                      ? 'Rescued by the breeder.'
                      : 'Alive.'}
            </p>
          </div>
        </div>
      )}

      <div className="panels">
        <div className="card-p">
          <h4>The crowd</h4>
          {crowd.buckets.some((b) => b.n) ? (
            <>
              <p>
                {(() => { const n = crowd.buckets.reduce((s, b) => s + b.n, 0); return `${n} simulated reaction${n === 1 ? '' : 's'}` })()} to {winner ? 'the winner' : featured?.species_name}, one base pair each.
              </p>
              <CrowdHelix buckets={crowd.buckets} />
              <div className="legend">
                {crowd.buckets.map((b) => (
                  <span key={b.label}>
                    <i style={{ background: b.tone === 'amber' ? 'var(--amber)' : b.tone === 'violet' ? 'var(--violet)' : 'var(--grey)' }} />
                    {b.n} {b.label}
                  </span>
                ))}
              </div>
              {crowd.kind && <SourceBadge kind={crowd.kind} label={crowd.judge} />}
            </>
          ) : (
            <p>No crowd reactions recorded for this ad yet.</p>
          )}
        </div>
        {(winner ?? featured) && <JevVerdictPanel ad={(winner ?? featured)!} />}
        <div className="card-p">
          <h4>Quality by generation</h4>
          <div className="seg" role="group" aria-label="Quality measure" style={{ margin: '0.2rem 0 0.5rem', flexWrap: 'wrap' }}>
            {QUALITY_MODES.map((m) => (
              <button
                key={m.key}
                className={qMode === m.key ? 'on' : ''}
                onClick={() => setQMode(m.key)}
                style={{ fontSize: '0.74rem', padding: '0.22rem 0.6rem', minHeight: 0, whiteSpace: 'nowrap' }}
              >
                {m.label}
              </button>
            ))}
          </div>
          <p>
            Solid = best, dashed = mean, per island; judged ads only (predator kills excluded).{' '}
            {qMode === 'quality'
              ? 'Quality = ½ crowd rating (absolute 1–5 panel score) + ½ Jev score, both AI, on 0–100.'
              : qMode === 'jev'
                ? 'Jev only: the independent judge agent’s score (AI), on 0–100.'
                : qMode === 'rating'
                  ? 'Crowd rating only: the simulated panel’s absolute 1–5 rating (AI), on 0–100.'
                  : 'Ensemble (relative): the selection fitness. It includes within-generation feed attention, rank-normalised per island, so it is relative by design and stays flat across generations.'}
          </p>
          <svg viewBox={`0 0 ${CW} ${CH}`} style={{ width: '100%' }} className="chart">
            {[0, 25, 50, 75, 100].map((t) => (
              <g key={t}>
                <line x1={cm.l} x2={CW - cm.r} y1={cy(t)} y2={cy(t)} className="grid" />
                <text x={cm.l - 8} y={cy(t) + 4} textAnchor="end">
                  {t}
                </text>
              </g>
            ))}
            {Array.from({ length: L.nGen }, (_, g) => (
              <text key={g} x={cx(g)} y={CH - 8} textAnchor="middle">
                gen {g}
              </text>
            ))}
            {L.islands.map((isl) => {
              const pts = S.filter((s) => s.island === isl)
              const c = islandColor(isl)
              return (
                <g key={isl}>
                  <path d={line(pts.map((p) => ({ gen: p.gen, v: p.best }))) ?? ''} stroke={c} strokeWidth={2.5} fill="none" strokeLinecap="round" />
                  <path d={line(pts.map((p) => ({ gen: p.gen, v: p.mean }))) ?? ''} stroke={c} strokeWidth={1.6} strokeDasharray="2 4" fill="none" strokeLinecap="round" />
                  {pts.map((p) => (
                    <circle key={p.gen} cx={cx(p.gen)} cy={cy(p.best)} r={4} fill="var(--paper)" stroke={c} strokeWidth={2} />
                  ))}
                </g>
              )
            })}
          </svg>
          <div className="legend">
            {L.islands.map((isl) => {
              const last = S.filter((s) => s.island === isl).at(-1)
              return (
                <span key={isl}>
                  <i style={{ background: islandColor(isl) }} />
                  {isl}
                  {last && ` best ${Math.round(last.best)} · mean ${Math.round(last.mean)}`}
                </span>
              )
            })}
          </div>
        </div>
        <div className="card-p">
          <h4>{winner ? 'The winning ad' : 'Leading idea'}</h4>
          {featured ? (
            <>
              <div className="ad-soft">
                <b>{featured.headline}</b>
                <span>
                  {featured.species_name} · {featured.island} · {featured.assets.length ? 'rendered visual' : 'text genome'}
                </span>
              </div>
              <div className="btn-row">
                <button className="primary" onClick={() => openAd(featured.id)}>
                  Open the ad
                </button>
                <Link className="btn" to={`${basePath}/winner`}>
                  Export
                </Link>
              </div>
            </>
          ) : (
            <p>No winner yet. Selection is still running.</p>
          )}
        </div>
      </div>
    </div>
  )
}
