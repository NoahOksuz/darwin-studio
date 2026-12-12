import { describe, expect, it } from 'vitest'
import fixture from '../dev/fixture.jsonl?raw'
import type { Event } from '../types'
import { initialState, reduce, reduceAll } from './reducer'

const events: Event[] = fixture
  .split('\n')
  .filter((l) => l.trim())
  .map((l) => JSON.parse(l))

describe('reducer on the synthetic fixture', () => {
  const s = reduceAll(events)

  it('builds the run', () => {
    expect(s.id).toBe('run_fixture_demo')
    expect(s.status).toBe('finished')
    expect(s.generations.map((g) => g.status)).toEqual(['committed', 'committed'])
    expect(Object.keys(s.ads)).toHaveLength(36)
    expect(s.lastSeq).toBe(events.length - 1)
  })

  it('tracks deaths, rescues, vetoes and locks', () => {
    const ads = Object.values(s.ads)
    expect(ads.filter((a) => a.killed_by === 'predator_truth').length).toBe(2)
    expect(ads.filter((a) => a.killed_by === 'predator_brand').length).toBe(1)
    expect(ads.some((a) => a.status === 'rescued')).toBe(true)
    expect(ads.filter((a) => a.status === 'vetoed')).toHaveLength(1)
    expect(s.brief.locked_genes).toEqual({ cta: 'Come in from the cold.' })
    expect(s.settings.selection_pressure).toBe(0.7)
    expect(s.humanLog.map((h) => h.type)).toContain('human_veto')
  })

  it('keeps every score labelled and simulated (no brox in the fixture)', () => {
    for (const rs of Object.values(s.reactions))
      for (const r of rs) {
        expect(r.simulated).toBe(true)
        expect(r.judge).toBe('Simulated panel (LLM fallback)')
      }
    expect(s.finals.brox_imported).toBe(false)
    expect(s.finals.finalist_ids).toHaveLength(3)
    expect(Object.values(s.finals.votes).reduce((a, b) => a + b, 0)).toBe(13)
    expect(s.winnerId).toBeTruthy()
    expect(s.cost_usd_total).toBeGreaterThan(0)
  })

  it('dedupes by seq and is order-independent', () => {
    let t = initialState()
    for (const e of events) t = reduce(reduce(t, e), e)
    expect(t.eventCount).toBe(events.length)
    const shuffled = [...events].reverse()
    expect(reduceAll(shuffled).ads).toEqual(s.ads)
  })

  it('applies brox import and unlock', () => {
    const last = events.length
    const id = s.finals.finalist_ids[0]
    const t = [
      { seq: last, ts: 0, run_id: s.id, type: 'finals_imported', data: { source: 'manual', reactions: [{ ad_id: id, judge: 'brox twins (real-person twins) — imported by hand', judge_kind: 'brox', score: 0.8, metrics: {}, simulated: false }] } },
      { seq: last + 1, ts: 0, run_id: s.id, type: 'human_lock_gene', data: { gene: 'cta', value: null, reason: 'x' } },
    ].reduce((st, e) => reduce(st, e as Event), s)
    expect(t.ads[id].fitness.brox).toBe(0.8)
    expect(t.finals.brox_imported).toBe(true)
    expect(t.brief.locked_genes).toEqual({})
  })
})

describe('reducer parity with backend/state.py (review fixes)', () => {
  const base = reduceAll(events)
  const adId = Object.keys(base.ads)[0]
  let seq = events.length
  const ev = (type: string, data: Record<string, unknown>): Event =>
    ({ seq: seq++, ts: 0, run_id: base.id, type, data }) as unknown as Event

  it('fatal log sets status error (data.fatal, not message text)', () => {
    const s = reduce(base, ev('log', { level: 'error', fatal: true, message: 'Evolution stopped: RuntimeError: boom' }))
    expect(s.status).toBe('error')
  })

  it('empty lineage_ad_ids vetoes nothing', () => {
    const before = base.ads[adId]
    const s = reduce(base, ev('human_veto', { ad_id: adId, lineage_ad_ids: [], reason: 'x' }))
    expect(s.ads[adId].status).toBe(before.status)
    expect(s.ads[adId].cause_of_death).toBe(before.cause_of_death)
  })

  it('asset cost and generation duration are copied', () => {
    let s = reduce(base, ev('asset_rendered', { ad_id: adId, asset: { kind: 'image', url: '/x.png', cost_usd: 0.04, model: 'm', prompt: '' } }))
    expect(s.ads[adId].cost_usd).toBeCloseTo((base.ads[adId].cost_usd ?? 0) + 0.04)
    s = reduce(s, ev('generation_committed', { generation: 0, commits: {}, stats: {}, duration_s: 12.5 }))
    expect(s.generations.find((g) => g.index === 0)?.duration_s).toBe(12.5)
  })

  it('simulated (TEST FIXTURE) brox reactions never become fitness.brox', () => {
    const r = { ad_id: adId, judge: 'TEST FIXTURE', judge_kind: 'brox', score: 0.75, metrics: {}, simulated: true }
    const s = reduce(base, ev('finals_imported', { reactions: [r], source: 'manual' }))
    expect('brox' in s.ads[adId].fitness).toBe(false)
    expect(s.finals.brox_imported).toBe(false)
    const s2 = reduce(s, ev('finals_imported', { reactions: [{ ...r, simulated: false, score: 0.4 }], source: 'manual' }))
    expect(s2.ads[adId].fitness.brox).toBeCloseTo(0.4)
    expect(s2.finals.brox_imported).toBe(true)
  })

  it('empty lock value unlocks', () => {
    const s = reduce(base, ev('human_lock_gene', { gene: 'cta', value: '' }))
    expect(s.brief.locked_genes.cta).toBeUndefined()
  })
})

describe('research phase (CONTRACT §8 v2)', () => {
  let seq = 0
  const ev = (type: string, data: Record<string, unknown>): Event =>
    ({ seq: seq++, ts: 1000 + seq, run_id: 'run_r', type, data }) as unknown as Event
  const src = { id: 'src_1', url: 'https://example.org/a', title: 'A', island: 'UK', query: 'q', provider: 'firecrawl', snippet: '', fetched_at: 0 }
  const fnd = { id: 'fnd_1', island: 'UK', category: 'seasonal', text: 'Dark by 4pm', source_ids: ['src_1'], confidence: 0.7, provider: 'firecrawl', dropped: false }
  const steps: Event[] = [
    ev('run_started', { run: { id: 'run_r', brief: { idea: 'An idea', islands: ['UK', 'Japan'] }, settings: {}, status: 'created' } }),
    ev('research_started', { idea: 'An idea', islands: ['UK', 'Japan'], provider: 'firecrawl', plan: [{ query_id: 'q1', island: 'UK', category: 'seasonal', query: 'uk winter' }] }),
    ev('research_query', { query_id: 'q1', island: 'UK', category: 'seasonal', query: 'uk winter', provider: 'firecrawl', status: 'running', results: 0 }),
    ev('research_source', { source: src }),
    ev('research_query', { query_id: 'q1', status: 'done', results: 1 }),
    ev('research_finding', { finding: fnd }),
    ev('research_competitor', { competitor: { name: 'Pret', island: 'UK', angle: 'speed', source_ids: ['src_1'], provider: 'firecrawl' } }),
    ev('research_profile', { profile: { island: 'UK', audience_notes: 'Londoners', persona_hints: ['p1'], seasonal_context: 'dark', cultural_notes: '', finding_ids: ['fnd_1'] } }),
    ev('brief_derived', { brief: { idea: 'An idea', product: 'Derived latte', brand: 'Derived brand', brand_rules: ['r1'], banned_claims: ['b1'] } }),
    ev('research_done', { provider: 'claude_web_search', fallback_used: true, cached: true, counts: { sources: 1, findings: 1, competitors: 1 }, credits_used: 3, cost_usd: 0.02, duration_s: 4.5 }),
    ev('research_awaiting_approval', {}),
  ]

  it('builds the dossier and pauses at the research gate', () => {
    const s = reduceAll(steps)
    expect(s.status).toBe('awaiting_research_approval')
    expect(s.research?.idea).toBe('An idea')
    expect(s.research?.sources).toHaveLength(1)
    expect(s.research?.findings[0].text).toBe('Dark by 4pm')
    expect(s.research?.competitors[0].name).toBe('Pret')
    expect(s.research?.islands.UK.audience_notes).toBe('Londoners')
    expect(s.research?.provider).toBe('claude_web_search')
    expect(s.research?.fallback_used).toBe(true)
    expect(s.research?.cached).toBe(true)
    expect(s.research?.credits_used).toBe(3)
    expect(s.research?.cost_usd).toBe(0.02)
    expect(s.research?.duration_s).toBe(4.5)
    expect(s.research?.approved).toBe(false)
    expect(s.brief.product).toBe('Derived latte')
    expect(s.researchUi.queries.q1.status).toBe('done')
    expect(s.researchUi.queries.q1.results).toBe(1)
    expect(s.researchUi.briefDerived).toBe(true)
  })

  it('is researching mid-way', () => {
    expect(reduceAll(steps.slice(0, 4)).status).toBe('researching')
  })

  it('drop finding + approve research', () => {
    let s = reduceAll(steps)
    s = reduce(s, ev('human_drop_finding', { finding_id: 'fnd_1', reason: 'wrong' }))
    expect(s.research?.findings[0].dropped).toBe(true)
    expect(s.humanLog.at(-1)?.reason).toBe('wrong')
    s = reduce(s, ev('human_approve_research', { brief: { ...s.brief, product: 'Edited latte' }, reason: 'ok' }))
    expect(s.status).toBe('running')
    expect(s.research?.approved).toBe(true)
    expect(s.brief.product).toBe('Edited latte')
    expect(s.brief.idea).toBe('An idea')
  })

  it('auto-approved research leaves researching when gen 0 starts', () => {
    const s = reduce(reduceAll(steps.slice(0, -1)), ev('generation_started', { generation: 0, phase: 'seed' }))
    expect(s.status).toBe('running')
  })

  it('the fixture has a research phase and ads cite findings', () => {
    const s = reduceAll(events)
    expect(s.research?.approved).toBe(true)
    expect(s.research?.findings.some((f) => f.dropped)).toBe(true)
    expect(s.research?.provider).toBe('synthetic')
    const gen0 = Object.values(s.ads).filter((a) => a.generation === 0)
    expect(gen0.every((a) => a.inspired_by.length > 0)).toBe(true)
    const ids = new Set(s.research?.findings.map((f) => f.id))
    expect(gen0.every((a) => a.inspired_by.every((id) => ids.has(id)))).toBe(true)
  })
})
