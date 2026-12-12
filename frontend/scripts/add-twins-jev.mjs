// Adds SYNTHETIC crowd-twin (CONTRACT §10) and Jev (CONTRACT §11) events to src/dev/fixture.jsonl
// so the UI can be developed offline. Idempotent: does nothing if the fixture already has crowd_assembled.
// Twins are simulated people; Jev's scores here are MockLLM-style fixture values, labelled SYNTHETIC FIXTURE.
// Usage: node scripts/add-twins-jev.mjs  (after make-fixture.mjs)
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const OUT = join(here, '..', 'src', 'dev', 'fixture.jsonl')
const src = readFileSync(OUT, 'utf8').split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l))
if (src.some((e) => e.type === 'crowd_assembled')) {
  console.log('fixture already has twins/Jev — nothing to do')
  process.exit(0)
}

let seed = 7
const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
const pick = (a) => a[Math.floor(rnd() * a.length)]
const r2 = (x) => Math.round(x * 100) / 100
const RUN_ID = src[0].run_id
const MODEL = 'claude-opus-5-5 (MockLLM, SYNTHETIC FIXTURE)'
const IDEA = src.find((e) => e.type === 'run_started')?.data.run.brief.idea ?? ''

const TWIN_PEOPLE = {
  UK: [['Priya', '25-34', 'Product manager', 'Zone 2 renter, hybrid PM'], ['Tom', '35-44', 'Secondary teacher', 'Walthamstow dad'], ['Grace', '65+', 'Retired teacher', 'Daily regular'], ['Kwame', '18-24', 'Student', 'Barista-curious student'], ['Siobhan', '35-44', 'Night-shift nurse', 'Night-shift nurse, 42'], ['Ollie', '25-34', 'Bike courier', 'Hackney commuter'], ['Fatima', '25-34', 'Architect', 'Zone 2 renter, hybrid PM'], ['Derek', '55-64', 'Cabbie', 'Daily regular']],
  Japan: [['Hana', '25-34', 'Office worker', 'Shibuya office worker, 28'], ['Kenji', '45-54', 'Salaryman', 'Salaryman commuter'], ['Yui', '18-24', 'Design student', 'Design student, 22'], ['Aiko', '55-64', 'Tea-ceremony teacher', 'Tea-ceremony teacher, 58'], ['Ren', '25-34', 'Game designer', 'Shibuya office worker, 28'], ['Mei', '35-44', 'Pharmacist', 'Seasonal-treat seeker'], ['Sora', '18-24', 'Barista', 'Design student, 22'], ['Takumi', '35-44', 'Engineer', 'Salaryman commuter']],
  US: [['Marcus', '35-44', 'ER nurse', 'Brooklyn nurse'], ['Jess', '25-34', 'Remote PM', 'Remote worker'], ['Dolores', '55-64', 'Diner owner', 'Diner regular'], ['Tyler', '18-24', 'College freshman', 'College student'], ['Aaliyah', '25-34', 'Graphic designer', 'Remote worker'], ['Sam', '45-54', 'Contractor', 'Early commuter'], ['Nina', '25-34', 'Paralegal', 'Brooklyn renter'], ['Gus', '65+', 'Retired firefighter', 'Diner regular']],
}
const INTERESTS = {
  UK: ['independent cafés', 'dry humour', 'rainy walks', 'local high streets', 'vinyl', 'sourdough', 'football', 'allotments'],
  Japan: ['seasonal limited drinks', 'minimal design', 'Instagram cafés', 'onsen trips', 'stationery', 'anime', 'tea ceremony', 'konbini sweets'],
  US: ['latte art', 'morning routines', 'diners', 'podcasts', 'running', 'neighborhood spots', 'thrifting', 'football'],
}
const VALUES = ['craft over hype', 'warmth and routine', 'value for money', 'small pleasures', 'community', 'quiet time', 'authenticity']
const TWIN_QUOTES = {
  buy: ['I’d actually walk over for this.', 'Sold — that’s my morning sorted.', 'Yes. Exactly my kind of place.'],
  share: ['Sending this to the group chat.', 'Pretty — I’d repost it.', 'My sister would love this.'],
  ignore: ['Seen a hundred of these.', 'Not for me, honestly.', 'Scrolled past before the cup appeared.'],
}
const JEV_QUOTES = ['Clear, warm and specific — the hook earns the second look.', 'Pretty, but it could be any café on any street.', 'The line is doing the work; the visual is generic.', 'Believable and on-brief. I’d run it.', 'Charming idea, muddy execution — I lost the product.', 'Sharp local insight. This one has a point of view.']

const out = []
const push = (ref, type, data, dt = 0.01) => out.push({ seq: 0, ts: Math.round((ref.ts + dt) * 1000) / 1000, run_id: RUN_ID, type, data })
const twinsOf = {}
const fitness = {} // ad id -> fitness so far
const scoredBy = {} // `${gen}|${island}` -> ad ids
let gen = 0

function assemble(ref, island) {
  const twins = TWIN_PEOPLE[island].map(([name, age, occ, seg], i) => {
    const runs = i < 5 ? 2 + Math.floor(rnd() * 3) : 1 // the first five were reused from earlier runs
    return {
      id: `twin_${island.toLowerCase()}_${i + 1}${Math.floor(rnd() * 0xfff).toString(16)}`,
      island, name, age_band: age, occupation: occ, segment: seg,
      interests: [pick(INTERESTS[island]), pick(INTERESTS[island]), pick(INTERESTS[island])].filter((x, k, a) => a.indexOf(x) === k),
      values: pick(VALUES),
      created_run_id: runs > 1 ? `run_earlier_${i}` : RUN_ID,
      idea_first_seen: runs > 1 ? pick(['A Brooklyn bakery launching a sourdough subscription', 'A Kyoto tea brand entering the UK']) : IDEA,
      finding_ids: [], runs_seen: runs, last_seen: ref.ts,
      provenance: 'synthesised by LLM from web research — simulated, not a real person',
    }
  })
  twinsOf[island] = twins
  push(ref, 'crowd_assembled', { island, twins, reused: twins.filter((t) => t.runs_seen > 1).length, new: twins.filter((t) => t.runs_seen <= 1).length }, -0.05)
}

for (const e of src) {
  if (e.type === 'generation_started') gen = e.data.generation
  if (e.type === 'research_awaiting_approval') {
    push(e, 'cost_update', { delta_usd: 0.0412, total_usd: 0, item: 'Jev feasibility (judge tier)', category: 'llm' }, -0.2)
    push(e, 'jev_feasibility', {
      score: 7.4, verdict: 'concerns',
      reasons: ['A seasonal oat latte is a credible, low-risk launch for an independent café.', 'Warmth and neighbourhood cues fit all three markets; the research backs “third place” positioning.', 'Japan responds to seasonal-limited framing — a natural fit for a winter drink.'],
      risks: ['Every café says “warm” — originality will decide it, not the product.', 'Origin and “organic” claims are a regulatory trap in Japan and the UK.'],
      quote: 'A sound idea with a crowded shelf: the product is fine, the story has to do the work.',
      model: MODEL, cost_usd: 0.0412,
    }, -0.1)
  }
  if (e.type === 'ad_scored' && !twinsOf[e.data.reaction.island]) assemble(e, e.data.reaction.island)
  if (e.type === 'judging_done') {
    const island = e.data.island
    const ids = scoredBy[`${gen}|${island}`] ?? []
    if (gen === 1 && island === 'US') {
      push(e, 'log', { level: 'warn', message: 'Jev unavailable (timeout) — crowd-only fitness for US gen 1', jev_fallback: true, island, generation: gen }, -0.1)
    } else {
      for (const id of ids) {
        const crowd = fitness[id].local_crowd
        const j = Math.round(Math.max(3, Math.min(9.6, crowd * 10 + (rnd() - 0.45) * 4)) * 10) / 10
        const ensemble = Math.round((0.5 * crowd + 0.5 * (j / 10)) * 10000) / 10000
        fitness[id] = { ...fitness[id], jev: j / 10, ensemble }
        const m = () => Math.round(Math.max(2, Math.min(10, j + (rnd() - 0.5) * 3)) * 10) / 10
        push(e, 'jev_scored', {
          ad_id: id, island, generation: gen, score: j,
          metrics: { strategy_fit: m(), originality: m(), believability: m(), claim_risk: m() },
          quote: pick(JEV_QUOTES), model: MODEL, jev_weight: 0.5,
          reaction: { ad_id: id, judge: 'Jev — independent judge agent (Claude Opus)', judge_kind: 'jev', island, score: j / 10, metrics: {}, quote: null, persona: 'Jev', provenance: 'SYNTHETIC FIXTURE', simulated: true },
          fitness: { ...fitness[id] },
        }, -0.1)
      }
    }
  }
  out.push(e)
  if (e.type === 'ad_scored') {
    const island = e.data.reaction.island
    const id = e.data.ad_id
    const score = e.data.reaction.score
    fitness[id] = { ...(fitness[id] ?? {}), ...e.data.fitness }
    ;(scoredBy[`${gen}|${island}`] ??= []).push(id)
    for (const t of twinsOf[island]) {
      const s = Math.max(0.05, Math.min(0.98, score + (rnd() - 0.5) * 0.4))
      const intent = Math.max(1, Math.min(5, Math.round(s * 5 + (rnd() - 0.5))))
      const appeal = Math.max(1, Math.min(5, Math.round(s * 5 + (rnd() - 0.4))))
      const would = intent >= 4 ? 'buy' : appeal >= 4 || s >= 0.5 ? 'share' : 'ignore'
      push(e, 'twin_reacted', { ad_id: id, twin_id: t.id, island, score: r2(s), would, metrics: { appeal, believability: 3, clarity: 4, brand_fit: 3, intent }, quote: pick(TWIN_QUOTES[would]) })
    }
  }
}
// renumber + make cost totals consistent
let total = 0
out.forEach((e, i) => {
  e.seq = i
  if (e.type === 'cost_update') {
    total = Math.round((total + e.data.delta_usd) * 10000) / 10000
    e.data.total_usd = total
  }
})
writeFileSync(OUT, out.map((e) => JSON.stringify(e)).join('\n') + '\n')
console.log(`wrote ${out.length} events (${out.length - src.length} twin/Jev events added) to ${OUT}`)
