// Cross-check: the TS reducer on a REAL backend events.jsonl must agree with backend GET /state.
// Opt-in: REAL_LOG=/path/events.jsonl REAL_STATE=/path/state.json npx vitest run tests-node/realLog.test.ts
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { reduceAll } from '../src/state/reducer'
import type { Event } from '../src/types'

const LOG = process.env.REAL_LOG
const STATE = process.env.REAL_STATE

describe.skipIf(!LOG || !STATE)('real backend log', () => {
  it('reduces to the same run state as the backend', () => {
    const events: Event[] = readFileSync(LOG!, 'utf8')
      .split('\n')
      .filter((l) => l.trim())
      .map((l) => JSON.parse(l))
    const back = JSON.parse(readFileSync(STATE!, 'utf8'))
    const s = reduceAll(events)
    expect(s.status).toBe(back.status)
    expect(s.current_generation).toBe(back.current_generation)
    expect(s.brief.locked_genes).toEqual(back.brief.locked_genes)
    expect(s.settings).toEqual(back.settings)
    expect(s.finals).toEqual(back.finals)
    expect(s.parent_run_id).toBe(back.parent_run_id)
    expect(Object.keys(s.ads).sort()).toEqual(Object.keys(back.ads).sort())
    const diffs: string[] = []
    for (const [id, b] of Object.entries<any>(back.ads)) {
      const a = s.ads[id]
      for (const k of ['status', 'killed_by', 'cause_of_death', 'generation', 'island', 'origin']) {
        if ((a as any)[k] !== b[k]) diffs.push(`${id}.${k}: ${(a as any)[k]} != ${b[k]}`)
      }
      if (JSON.stringify(a.fitness) !== JSON.stringify(b.fitness)) diffs.push(`${id}.fitness`)
      if (a.assets.length !== b.assets.length) diffs.push(`${id}.assets`)
    }
    expect(diffs.slice(0, 20)).toEqual([])
    const gens = s.generations.map((g) => [g.index, g.status, g.ad_ids.length, JSON.stringify(g.commits), g.judge_used, g.fallback_used])
    const bgens = back.generations.map((g: any) => [g.index, g.status, g.ad_ids.length, JSON.stringify(g.commits), g.judge_used, g.fallback_used])
    expect(gens).toEqual(bgens)
    // v2 research phase: dossier, derived/approved brief and every ad's citations agree
    const pick = (b: any) => ({ product: b.product, brand: b.brand, audience_notes: b.audience_notes,
      brand_rules: b.brand_rules, banned_claims: b.banned_claims, idea: b.idea, islands: b.islands })
    expect(pick(s.brief)).toEqual(pick(back.brief))
    if (back.research) {
      const r: any = s.research
      expect(r).toBeTruthy()
      for (const k of ['provider', 'fallback_used', 'cached', 'credits_used', 'approved']) expect(r[k]).toEqual(back.research[k])
      expect(r.findings.map((f: any) => [f.id, f.dropped, f.provider, f.source_ids])).toEqual(
        back.research.findings.map((f: any) => [f.id, f.dropped, f.provider, f.source_ids]))
      expect(r.sources.map((x: any) => x.id)).toEqual(back.research.sources.map((x: any) => x.id))
      expect(r.competitors.map((x: any) => x.name)).toEqual(back.research.competitors.map((x: any) => x.name))
      expect(Object.keys(r.islands).sort()).toEqual(Object.keys(back.research.islands).sort())
    }
    const cite: string[] = []
    for (const [id, b] of Object.entries<any>(back.ads)) {
      if (JSON.stringify(s.ads[id].inspired_by ?? []) !== JSON.stringify(b.inspired_by ?? [])) cite.push(id)
    }
    expect(cite).toEqual([])
  })
})
