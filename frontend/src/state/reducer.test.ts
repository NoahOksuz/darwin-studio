import { describe, expect, it } from 'vitest'
import fixture from '../dev/fixture.jsonl?raw'
import type { Event } from '../types'
import { DEFAULT_SETTINGS, SOURCE_LABELS, displayJudge, crowdFitness, jevScore10, primaryFitness } from '../types'
import { initialState, lessonsUsedBy, reduce, reduceAll } from './reducer'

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
        expect(displayJudge(r.judge)).toBe(SOURCE_LABELS.local_crowd)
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

describe('cross-idea memory (CONTRACT §9 v3)', () => {
  const lesson = (id: string, polarity: 'works' | 'fails', run_id = 'run_old') => ({
    id, run_id, idea: 'An older idea', island: 'Japan', polarity, text: `lesson ${id}`, wins: 3, total: 4, evidence_ad_ids: ['ad_x'], source: 'llm_distilled',
  })
  const mk = (seq: number, type: string, data: Record<string, unknown>) => ({ seq, ts: 1000 + seq, run_id: 'run_m', type, data }) as unknown as Event

  it('prior_lessons_loaded fills prior_lessons and keeps cross_idea_stats', () => {
    const stats = { Japan: { emotion: [{ value: 'calm', win_rate: 0.8, n: 5 }] } }
    const s = reduceAll([
      mk(0, 'run_started', { run: { id: 'run_m', brief: { idea: 'x' } } }),
      mk(1, 'prior_lessons_loaded', { lessons: [lesson('lsn_a', 'works'), { text: 'no id — dropped' }, { id: 'lsn_b' }], cross_idea_stats: stats, ms: 12.5, backend: 'turingdb' }),
    ])
    expect(s.prior_lessons.map((l) => l.id)).toEqual(['lsn_a', 'lsn_b'])
    expect(s.prior_lessons[1].polarity).toBe('works') // defaults filled in
    expect(s.prior_lessons[1].evidence_ad_ids).toEqual([])
    expect(s.crossIdeaStats).toEqual(stats)
    expect(s.priorLessonsInfo).toMatchObject({ ms: 12.5, backend: 'turingdb' })
    expect(s.lessons).toEqual([])
  })

  it('lessons_learned fills lessons; ads keep lessons_used and resolve them', () => {
    const s = reduceAll([
      mk(0, 'run_started', { run: { id: 'run_m' } }),
      mk(1, 'prior_lessons_loaded', { lessons: [lesson('lsn_a', 'works'), lesson('lsn_f', 'fails')], cross_idea_stats: {}, ms: 1, backend: 'memory' }),
      mk(2, 'ad_born', { ad: { id: 'ad_1', run_id: 'run_m', generation: 0, island: 'Japan', parents: [], origin: 'seed', mutated_genes: [], genome: {}, headline: 'h', script: 's', species_name: 'A b', status: 'alive', cost_usd: 0, created_at: 0, lessons_used: ['lsn_f', 'lsn_missing'] } }),
      mk(3, 'ad_born', { ad: { id: 'ad_2', run_id: 'run_m', generation: 0, island: 'UK', parents: [], origin: 'seed', mutated_genes: [], genome: {}, headline: 'h', script: 's', species_name: 'C d', status: 'alive', cost_usd: 0, created_at: 0 } }),
      mk(4, 'lessons_learned', { lessons: [lesson('lsn_new', 'works', 'run_m')], commit: 'c1' }),
    ])
    expect(s.lessons.map((l) => l.id)).toEqual(['lsn_new'])
    expect(s.lessonsCommit).toBe('c1')
    expect(s.prior_lessons).toHaveLength(2)
    expect(s.ads.ad_2.lessons_used).toEqual([])
    expect(lessonsUsedBy(s, s.ads.ad_1).map((l) => l.polarity)).toEqual(['fails'])
  })

  it('the synthetic fixture carries prior lessons, lessons_used and learned lessons', () => {
    const s = reduceAll(events)
    expect(s.prior_lessons.length).toBeGreaterThan(0)
    expect(s.lessons.length).toBeGreaterThan(0)
    expect(Object.values(s.ads).some((a) => (a.lessons_used ?? []).length > 0)).toBe(true)
    for (const a of Object.values(s.ads)) expect(lessonsUsedBy(s, a)).toHaveLength((a.lessons_used ?? []).length)
  })
})

describe('persistent crowd twins (CONTRACT §10 v4)', () => {
  const mk = (seq: number, type: string, data: Record<string, unknown>) => ({ seq, ts: 1000 + seq, run_id: 'run_t', type, data }) as unknown as Event
  const twin = (id: string, island = 'UK', runs_seen = 1) => ({
    id, island, name: `Name ${id}`, age_band: '25-34', occupation: 'nurse', segment: 'commuters', interests: ['rain', 'local'],
    values: 'honesty', created_run_id: 'run_old', idea_first_seen: 'old idea', finding_ids: ['fnd_1'], runs_seen,
    provenance: 'synthesised by LLM from web research — simulated, not a real person',
  })

  it('crowd_assembled fills twins + crowdInfo; twin_reacted only counts votes per ad', () => {
    const s = reduceAll([
      mk(0, 'run_started', { run: { id: 'run_t' } }),
      mk(1, 'crowd_assembled', { island: 'UK', twins: [twin('twin_a', 'UK', 2), twin('twin_b')], reused: 1, new: 1 }),
      mk(2, 'crowd_assembled', { island: 'Japan', twins: [twin('twin_c', 'Japan')], reused: 0, new: 1 }),
      mk(3, 'twin_reacted', { ad_id: 'ad_1', twin_id: 'twin_a', island: 'UK', score: 0.8, would: 'buy', metrics: { appeal: 5, believability: 4, clarity: 4, brand_fit: 4, intent: 5 }, quote: 'yes' }),
      mk(4, 'twin_reacted', { ad_id: 'ad_1', twin_id: 'twin_b', island: 'UK', score: 0.6, would: 'share', metrics: {}, quote: 'ok' }),
      mk(5, 'twin_reacted', { ad_id: 'ad_1', twin_id: 'twin_b', island: 'UK', score: 0.2, would: 'nonsense', metrics: {}, quote: 'no' }),
    ])
    expect(Object.keys(s.twins).sort()).toEqual(['twin_a', 'twin_b', 'twin_c'])
    expect(s.twins.twin_a.runs_seen).toBe(2)
    expect(s.crowdInfo.UK).toMatchObject({ reused: 1, new: 1, seq: 1 })
    expect(s.crowdInfo.Japan).toMatchObject({ reused: 0, new: 1 })
    expect(s.twinVotes.ad_1).toEqual({ buy: 1, share: 1, ignore: 1 })
    expect(s.twinReactions.twin_a).toEqual([{ ad_id: 'ad_1', score: 0.8, would: 'buy', quote: 'yes', seq: 3 }])
    expect(s.twinReactions.twin_b.map((r) => r.would)).toEqual(['share', 'ignore'])
    expect(s.twinReactions.twin_c).toBeUndefined()
  })

  it('feed_round fills per-ad attention (stops + 0.5*shares) / twins', () => {
    const s = reduceAll([
      mk(0, 'run_started', { run: { id: 'run_t' } }),
      mk(1, 'feed_round', {
        island: 'UK', generation: 1, ad_ids: ['ad_1', 'ad_2', 'ad_3'], n_twins: 4,
        picks: [
          { twin_id: 't1', stop: 'ad_1', share: 'ad_1' },
          { twin_id: 't2', stop: 'ad_1', share: null },
          { twin_id: 't3', stop: 'ad_2', share: null },
          { twin_id: 't4', stop: 'ad_1', share: 'ad_2' },
        ],
      }),
    ])
    expect(s.attention.ad_1).toMatchObject({ stops: 3, shares: 1, attention: 3.5 / 4, island: 'UK', generation: 1, seq: 1 })
    expect(s.attention.ad_2).toMatchObject({ stops: 1, shares: 1, attention: 1.5 / 4 })
    expect(s.attention.ad_3).toMatchObject({ stops: 0, shares: 0, attention: 0 })
  })

  it('keeps jev_fallback logs flagged with their island', () => {
    const s = reduceAll([
      mk(0, 'run_started', { run: { id: 'run_t' } }),
      mk(1, 'log', { level: 'warn', message: 'Jev unavailable', jev_fallback: true, island: 'US', generation: 1 }),
      mk(2, 'log', { level: 'info', message: 'plain' }),
    ])
    expect(s.logs[0]).toMatchObject({ jev_fallback: true, island: 'US', generation: 1 })
    expect(s.logs[1].jev_fallback).toBeUndefined()
  })

  it('the synthetic fixture carries twins, votes and Jev verdicts', () => {
    const f = reduceAll(events)
    expect(Object.keys(f.twins).length).toBeGreaterThan(10)
    expect(Object.values(f.twins).every((t) => /not a real person/.test(t.provenance))).toBe(true)
    expect(f.jev_feasibility?.verdict).toBeTruthy()
    expect(Object.keys(f.jev).length).toBeGreaterThan(10)
    expect(f.logs.some((l) => l.jev_fallback)).toBe(true)
    const tw = Object.keys(f.twinReactions)[0]
    expect(f.twinReactions[tw].length).toBeGreaterThan(0)
  })
})

describe('Jev, the independent judge agent (CONTRACT §11)', () => {
  const mk = (seq: number, type: string, data: Record<string, unknown>): Event =>
    ({ seq, ts: seq, run_id: 'run_j', type, data }) as unknown as Event
  const genome = { hook: 'h', angle: 'a', emotion: 'e', format: 'f', visual_motif: 'v', claim: 'c', cta: 't', audience_lens: 'l' }
  const ad = (id: string) => ({
    id, run_id: 'run_j', generation: 0, island: 'UK', parents: [], origin: 'seed', mutated_genes: [], inspired_by: [],
    genome, headline: 'H', script: 'S', species_name: 'X', status: 'alive', fitness: {}, assets: [], cost_usd: 0, created_at: 0,
  })
  const base = [
    mk(0, 'run_started', { run: { id: 'run_j' } }),
    mk(1, 'jev_feasibility', { score: 7.4, verdict: 'pass', reasons: ['a', 'b'], risks: ['r'], quote: 'Worth it.', model: 'claude-opus-5-5', cost_usd: 0.01 }),
    mk(2, 'generation_started', { generation: 0, phase: 'seed' }),
    mk(3, 'ad_born', { ad: ad('ad_1') }),
    mk(4, 'ad_scored', { ad_id: 'ad_1', reaction: null, fitness: { local_crowd: 0.4 } }),
    mk(5, 'jev_scored', {
      ad_id: 'ad_1', island: 'UK', generation: 0, score: 8, quote: 'Sharp.', model: 'claude-opus-5-5',
      metrics: { strategy_fit: 8, originality: 7, believability: 9, claim_risk: 9 },
      fitness: { local_crowd: 0.4, jev: 0.8, ensemble: 0.6 },
    }),
  ]

  it('stores the feasibility verdict and per-ad verdicts; ensemble becomes the primary fitness', () => {
    const s = reduceAll(base)
    expect(s.jev_feasibility).toMatchObject({ score: 7.4, verdict: 'pass', quote: 'Worth it.' })
    expect(s.ads.ad_1.fitness).toEqual({ local_crowd: 0.4, jev: 0.8, ensemble: 0.6 })
    expect(primaryFitness(s.ads.ad_1)).toBe(0.6)
    expect(crowdFitness(s.ads.ad_1)).toBe(0.4)
    expect(jevScore10(s.ads.ad_1)).toBe(8)
    expect(s.jev.ad_1).toMatchObject({ score: 8, quote: 'Sharp.', metrics: { claim_risk: 9 } })
  })

  it('re-weighs the current generation when jev_weight changes (mirrors state.py)', () => {
    const s = reduceAll([
      ...base,
      mk(6, 'human_set_pressure', { settings: { ...DEFAULT_SETTINGS, jev_weight: 1 }, changed: { jev_weight: 1 }, reason: '' }),
    ])
    expect(s.settings.jev_weight).toBe(1)
    expect(s.ads.ad_1.fitness.ensemble).toBe(0.8)
  })
})

describe('displayJudge maps legacy judge strings', () => {
  it('maps the old panel label and judge kinds to today\'s labels', () => {
    expect(displayJudge('Simulated panel (LLM fallback)')).toBe('Simulated crowd — digital twins (LLM)')
    expect(displayJudge('local_crowd')).toBe('Simulated crowd — digital twins (LLM)')
    expect(displayJudge('jev')).toBe(SOURCE_LABELS.jev)
    expect(displayJudge('Some other judge')).toBe('Some other judge')
    expect(displayJudge(null)).toBe('')
  })
})

describe('winner video scripts + voice (CONTRACT §13)', () => {
  const mk = (seq: number, type: string, data: Record<string, unknown>): Event =>
    ({ seq, ts: seq, run_id: 'r', type, data }) as unknown as Event
  const script = (id: string, n: number) => ({
    id,
    ad_id: 'ad_w',
    run_id: 'r',
    n,
    title: `Script ${n}`,
    concept: 'c',
    target: 't',
    duration_s: 20,
    scenes: [{ idx: 0, start_s: 0, end_s: 20, shot: 's', camera: 'c', on_screen_text: '', visual_prompt: 'v', motion_prompt: 'm' }],
    voiceover: { text: 'hello', language: 'en' },
    voice_spec: { gender: 'female', age: 'young', accent: 'british RP', language: 'en', delivery: 'warm', pace: 'medium', energy: 3, notes: '' },
    music_mood: 'soft',
    rationale: 'r',
    created_by: 'claude',
  })
  const choice = { script_id: 'scr_2', provider: 'elevenlabs', voice_id: 'v1', name: 'Alice', gender: 'female', age: 'young', accent: 'british', language: 'en', descriptive: 'warm', use_case: 'narration', preview_url: 'https://x/p.mp3', match_score: 0.9, why: 'fits', candidates: [] }
  const asset = { kind: 'audio', url: '/runs/r/assets/scr_2_vo.mp3', model: 'elevenlabs:eleven_multilingual_v2', prompt: '', cost_usd: 0.01 }

  it('builds run.scripts from the five events', () => {
    const s = reduceAll([
      mk(0, 'scripts_generated', { ad_id: 'ad_w', scripts: [script('scr_1', 1), script('scr_2', 2)] }),
      mk(1, 'script_scored', { ad_id: 'ad_w', score: { script_id: 'scr_1', island: 'UK', crowd: 0.5, jev: 0.6, fitness: 0.55, top_quotes: [] } }),
      mk(2, 'script_scored', { ad_id: 'ad_w', score: { script_id: 'scr_2', island: 'UK', crowd: 0.8, jev: 0.7, fitness: 0.75, top_quotes: ['yes'] } }),
      mk(3, 'script_selected', { ad_id: 'ad_w', script_id: 'scr_2', by: 'crowd+jev', reason: 'best fitness' }),
      mk(4, 'voice_matched', { ad_id: 'ad_w', script_id: 'scr_2', choice }),
      mk(5, 'voiceover_rendered', { ad_id: 'ad_w', script_id: 'scr_2', asset }),
    ])
    const x = s.scripts.ad_w
    expect(x.scripts.map((sc) => sc.id)).toEqual(['scr_1', 'scr_2'])
    expect(x.scores.scr_2.fitness).toBe(0.75)
    expect(x.selected).toBe('scr_2')
    expect(x.selected_by).toBe('crowd+jev')
    expect(x.voice.scr_2.name).toBe('Alice')
    expect(x.voiceovers.scr_2.kind).toBe('audio')
    expect(s.humanLog).toHaveLength(0)
  })

  it('a human override replaces the selection and is logged; re-generation replaces by id', () => {
    const s = reduceAll([
      mk(0, 'scripts_generated', { ad_id: 'ad_w', scripts: [script('scr_1', 1), script('scr_2', 2)] }),
      mk(1, 'script_selected', { ad_id: 'ad_w', script_id: 'scr_2', by: 'crowd+jev', reason: '' }),
      mk(2, 'script_selected', { ad_id: 'ad_w', script_id: 'scr_1', by: 'human', reason: 'calmer voice' }),
      mk(3, 'scripts_generated', { ad_id: 'ad_w', scripts: [{ ...script('scr_1', 1), title: 'New' }] }),
    ])
    const x = s.scripts.ad_w
    expect(x.selected).toBe('scr_1')
    expect(x.selected_by).toBe('human')
    expect(x.selected_reason).toBe('calmer voice')
    expect(x.scripts).toHaveLength(2)
    expect(x.scripts.find((sc) => sc.id === 'scr_1')?.title).toBe('New')
    expect(s.humanLog.map((h) => h.type)).toEqual(['script_selected'])
  })

  it('ignores events without an ad id and starts empty', () => {
    expect(initialState().scripts).toEqual({})
    const s = reduceAll([mk(0, 'script_scored', { score: { script_id: 'scr_1' } })])
    expect(s.scripts).toEqual({})
  })
})
