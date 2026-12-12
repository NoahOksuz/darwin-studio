// Generates src/dev/fixture.jsonl — a realistic, contract-shaped SYNTHETIC event log
// (2 generations x 3 islands x 6 ads) for developing the UI without a backend.
// All crowd scores are simulated (local_crowd); NO brox results are included (never fabricated).
// Usage: node scripts/make-fixture.mjs
import { writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const OUT = join(here, '..', 'src', 'dev', 'fixture.jsonl')

let seed = 42
const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
const pick = (a) => a[Math.floor(rnd() * a.length)]
const r2 = (x) => Math.round(x * 100) / 100

const RUN_ID = 'run_fixture_demo'
const ISLANDS = ['UK', 'Japan', 'US']
const POP = 6
const LABEL = {
  mirofish: 'Simulated crowd (MiroFish)',
  local_crowd: 'Simulated panel (LLM fallback)',
  predator_brand: 'Predator: brand-safety agent (LLM)',
  predator_truth: 'Predator: truth/claims agent (LLM)',
}

const POOLS = {
  hook: {
    UK: ["Right, it's properly cold out.", 'The 7:42 is late again.', "Your nan's kitchen, on Bethnal Green Road.", 'Rain on the window, cinnamon in the cup.', "Queue's out the door for a reason."],
    Japan: ['The first frost on the shrine steps.', 'Steam rises. The city slows.', 'A quiet cup before the Yamanote line.', 'Kotatsu warmth, to go.', 'Seasonal, like the first snow.'],
    US: ["It's 6am and you've got this.", "Pumpkin spice called. We didn't answer.", 'Your commute just got an upgrade.', 'Hands cold? Fixed.', "The block's favorite winter ritual."],
  },
  angle: ['craft spice blend roasted in-house', 'neighbourhood warmth in a cup', 'a small seasonal ritual', 'oat milk that actually foams', 'baristas who know your name'],
  emotion: ['nostalgic', 'cosy', 'playful', 'aspirational', 'calm', 'urgent'],
  format: ['testimonial', 'POV', 'story', 'demo', 'before/after', 'street interview'],
  visual_motif: {
    UK: ['steam curling over a rain-fogged window', 'mittens wrapped around a ceramic cup', 'cinnamon stick on a scuffed oak counter'],
    Japan: ['a snowy torii gate at dawn', 'steam over a single ceramic cup, minimal', 'paper lantern glow on a wet street'],
    US: ['neon diner sign reflected in the cup', 'latte art in slow motion', 'a brownstone stoop with two cups'],
  },
  claim: ['spices ground fresh every morning', 'oat milk steamed to order', 'roasted two streets away'],
  cta: ['Come in from the cold.', 'Find us on Redchurch Street.', 'Make it your winter ritual.', 'Grab one on the way in.'],
  audience_lens: ['commuters', 'night-shift nurses', 'students cramming', 'dog walkers', 'remote workers', 'locals who hate chains'],
}
const GENUS = ['Espresso', 'Latte', 'Cinnamomum', 'Avena', 'Spuma', 'Lactis', 'Crema', 'Vapor']
const EPITHET = ['sentimentalis', 'nostalgica', 'commutans', 'fumosa', 'tranquilla', 'urbanus', 'hibernalis', 'ludens', 'matutina', 'vicinalis', 'pruinosa', 'fervida']
const PERSONAS = {
  UK: ['Priya, 29, Hackney commuter', 'Tom, 41, Walthamstow dad', 'Grace, 67, retired teacher', 'Kwame, 24, barista-curious student'],
  Japan: ['Hana, 31, Shibuya office worker', 'Kenji, 45, salaryman', 'Yui, 22, design student', 'Aiko, 58, tea-ceremony teacher'],
  US: ['Marcus, 34, Brooklyn nurse', 'Jess, 27, remote PM', 'Dolores, 62, diner regular', 'Tyler, 19, college freshman'],
}

let seq = 0
let ts = 1797062400 // 2026-12-12 ~12:00 UTC
const events = []
let cost = 0
const emit = (type, data, dt = 0.4) => {
  ts += dt
  events.push({ seq: seq++, ts: Math.round(ts * 1000) / 1000, run_id: RUN_ID, type, data: structuredClone(data) })
}
const spend = (delta, item, category = 'llm') => {
  cost = Math.round((cost + delta) * 10000) / 10000
  emit('cost_update', { delta_usd: delta, total_usd: cost, item, category }, 0.1)
}

const IDEA = 'A London specialty café launching a winter drink'
const brief = {
  idea: IDEA,
  product: 'Winter spiced oat-milk latte',
  brand: 'Ember & Oak (London specialty café)',
  audience_notes: 'Commuters and locals who value craft coffee, warmth and neighbourhood spaces.',
  brand_rules: ['Tone is warm and local', 'No health claims', 'No discount or price-promotion language'],
  banned_claims: ['health benefits', 'boosts immunity', 'cheapest', '% off', 'free'],
  locked_genes: {},
  islands: ISLANDS,
  population_per_island: POP,
  generations: 2,
  product_image_url: null,
}
let settings = {
  selection_pressure: 0.5, elite_count: 2, parents_count: 3, mutation_rate: 0.3, exploration: 0.25,
  judge: 'auto', auto_approve: false, migrate_every: 1, render_survivors: true,
  research: 'auto', research_queries_per_island: 4, auto_approve_research: false,
}

const ads = {}
let adCounter = 0
const usedSpecies = new Set()
function species() {
  for (;;) {
    const n = `${pick(GENUS)} ${pick(EPITHET)}`
    if (!usedSpecies.has(n)) { usedSpecies.add(n); return n }
  }
}
function headlineFor(g) {
  return `${g.hook.replace(/[.!?]$/, '')} — ${g.angle}.`.replace(/^./, (c) => c.toUpperCase())
}
function scriptFor(g, island) {
  return `${g.hook} ${island === 'Japan' ? 'A moment of warmth:' : 'Meet our winter latte:'} ${g.angle}, ${g.claim}. Shot as a ${g.format}, for ${g.audience_lens}. ${g.cta}`
}
function makeAd(gen, island, genome, extra = {}) {
  const id = `ad_${(++adCounter).toString(16).padStart(4, '0')}${Math.floor(rnd() * 0xffff).toString(16).padStart(4, '0')}`
  const ad = {
    id, run_id: RUN_ID, generation: gen, island, parents: [], origin: 'seed', mutated_genes: [],
    genome, headline: headlineFor(genome), script: scriptFor(genome, island), species_name: species(),
    inspired_by: [],
    status: 'alive', fitness: {}, cause_of_death: null, killed_by: null, assets: [],
    cost_usd: 0.0021, created_at: ts, ...extra,
  }
  ads[id] = ad
  return ad
}
function seedGenome(island) {
  return {
    hook: pick(POOLS.hook[island]), angle: pick(POOLS.angle), emotion: pick(POOLS.emotion), format: pick(POOLS.format),
    visual_motif: pick(POOLS.visual_motif[island]), claim: pick(POOLS.claim), cta: pick(POOLS.cta), audience_lens: pick(POOLS.audience_lens),
  }
}

// ------------------------------------------------------------------ run
emit('run_started', { run: { id: RUN_ID, brief, settings, status: 'running', current_generation: -1, generations: [], finals: { finalist_ids: [], labels: {}, votes: {}, voting_open: false, brox_imported: false, brox_source: null }, parent_run_id: null, forked_from_generation: null, cost_usd_total: 0, created_at: ts } }, 0)
emit('log', { level: 'info', message: 'LLM: MockLLM (offline, deterministic). Gene bank: memory. SYNTHETIC FIXTURE.' }, 0.2)

// ------------------------------------------------------------------ research phase (CONTRACT §8 v2)
// SYNTHETIC: provider 'synthetic', example.org URLs — never presented as real research.
const PROVIDER = 'synthetic'
const CATS = ['demographics', 'competitors', 'seasonal', 'regulation']
const RESEARCH = {
  UK: {
    queries: ['London coffee drinkers age profile 2026', 'London specialty coffee chains winter campaigns', 'UK December weather commuting habits', 'ASA rules food and drink health claims'],
    findings: [
      ['demographics', '25–39 year-old renters in Zone 2 are the heaviest specialty-coffee buyers; many work hybrid and visit locals mid-morning.', 0.7],
      ['competitors', 'Big chains lead winter with red cups and nostalgia; independents win on “know your barista” intimacy.', 0.65],
      ['seasonal', 'Dark by 4pm, frequent drizzle: warmth and shelter cues outperform “festive” cues in early December.', 0.6],
      ['regulation', 'ASA/CAP code: no health or immunity claims for food and drink without authorised wording.', 0.8],
      ['culture', 'Londoners distrust hype; understated, self-aware humour lands better than superlatives.', 0.55],
    ],
    competitors: [['Pret A Manger', 'subscription value, speed'], ['Gail’s', 'bakery warmth, neighbourhood premium'], ['Starbucks', 'red cup nostalgia, seasonal menu']],
    profile: { audience_notes: 'Hybrid-working 25–39s in inner London who treat the local café as a third place; sceptical of chains and hype.', persona_hints: ['Zone 2 renter, 31, hybrid PM', 'Retired teacher, 67, daily regular', 'Night-shift nurse, 42'], seasonal_context: 'Short, wet December days; Christmas markets; commuters seeking shelter and warmth.', cultural_notes: 'Understatement and dry humour; local pride in independent high streets.' },
  },
  Japan: {
    queries: ['Tokyo café culture demographics', 'Japan convenience store winter drinks campaigns', 'Japan winter seasonal limited (kisetsu gentei) drinks', 'Japan advertising regulation food claims'],
    findings: [
      ['demographics', 'Office workers in their 20s–30s buy seasonal café drinks as small treats, often shared on Instagram.', 0.65],
      ['competitors', 'Convenience stores and Starbucks Japan launch “kisetsu gentei” winter drinks with strong visual identity.', 0.7],
      ['seasonal', 'Seasonal-limited framing and first-snow imagery drive trial; December bonus season lifts treat spending.', 0.6],
      ['regulation', 'Act against Unjustifiable Premiums and Misleading Representations: avoid unverifiable origin or quality claims.', 0.75],
    ],
    competitors: [['Starbucks Japan', 'seasonal-limited drinks, visual collectibility'], ['Doutor', 'affordable everyday warmth']],
    profile: { audience_notes: 'Urban 20–35 office workers who seek small seasonal pleasures and calm moments in busy days.', persona_hints: ['Shibuya office worker, 28', 'Design student, 22', 'Tea-ceremony teacher, 58'], seasonal_context: 'Early winter, first frost, year-end bonus season and bōnenkai gatherings.', cultural_notes: 'Seasonality (kisetsukan), understatement, aesthetic minimalism.' },
  },
  US: {
    queries: ['US specialty coffee consumers demographics', 'US coffee chain holiday campaigns', 'US December holiday season coffee habits', 'FTC advertising guidelines food claims'],
    findings: [
      ['demographics', 'Gen Z and young millennials drive cold-weather specialty drink trial, heavily via mobile order.', 0.6],
      ['competitors', 'Chains own “pumpkin spice” and holiday cups; independents position as anti-chain and local.', 0.7],
      ['seasonal', 'Holiday season framing and gifting are everywhere by December; fatigue with PSL-style hype is common.', 0.55],
      ['regulation', 'FTC: objective claims need substantiation; “best”/“healthiest” require evidence.', 0.75],
    ],
    competitors: [['Starbucks', 'holiday cups, rewards app'], ['Dunkin’', 'speed, value, everyday fuel']],
    profile: { audience_notes: 'Busy urban 19–40s on the move who want an upgrade to their commute and like supporting local spots.', persona_hints: ['Brooklyn nurse, 34', 'Remote PM, 27', 'College freshman, 19'], seasonal_context: 'Holiday season, cold snaps on the East Coast, gifting and festive fatigue.', cultural_notes: 'Optimistic, direct tone; “support local” is a strong value.' },
  },
}
const plan = []
for (const island of ISLANDS) RESEARCH[island].queries.forEach((q, i) => plan.push({ query_id: `q_${island.toLowerCase()}_${i}`, island, category: CATS[i], query: q }))
emit('research_started', { idea: IDEA, islands: ISLANDS, provider: PROVIDER, plan }, 0.4)
const findingIds = { UK: [], Japan: [], US: [] }
let srcN = 0
let fndN = 0
for (const island of ISLANDS) {
  const R = RESEARCH[island]
  const srcIds = []
  for (const [i, q] of R.queries.entries()) {
    const query_id = `q_${island.toLowerCase()}_${i}`
    emit('research_query', { query_id, island, category: CATS[i], query: q, provider: PROVIDER, status: 'running', results: 0 }, 0.25)
    const n = i === 2 && island === 'US' ? 0 : 2
    for (let k = 0; k < n; k++) {
      const id = `src_${(++srcN).toString(16).padStart(6, '0')}`
      srcIds.push(id)
      emit('research_source', { source: { id, url: `https://example.org/synthetic/${island.toLowerCase()}/${CATS[i]}-${k + 1}`, title: `[synthetic] ${q} — sample ${k + 1}`, island, query: q, provider: PROVIDER, snippet: 'Synthetic sample text for offline development. Not real research.', fetched_at: ts } }, 0.2)
    }
    emit('research_query', { query_id, island, category: CATS[i], query: q, provider: PROVIDER, status: n ? 'done' : 'failed', results: n }, 0.3)
  }
  for (const [j, [category, text, confidence]] of R.findings.entries()) {
    const id = `fnd_${(++fndN).toString(16).padStart(6, '0')}`
    findingIds[island].push(id)
    emit('research_finding', { finding: { id, island, category, text, source_ids: srcIds.slice((j * 2) % srcIds.length, ((j * 2) % srcIds.length) + (j % 2) + 1), confidence, provider: PROVIDER, dropped: false } }, 0.35)
  }
  for (const [name, angle] of R.competitors) emit('research_competitor', { competitor: { name, island, angle, source_ids: [srcIds[1]], provider: PROVIDER } }, 0.25)
  spend(0.0062, `research extraction ${island}`, 'llm')
}
const globalFinding = `fnd_${(++fndN).toString(16).padStart(6, '0')}`
emit('research_finding', { finding: { id: globalFinding, island: null, category: 'channels', text: 'Short vertical video (Reels/TikTok/Shorts) is the main discovery channel for café launches in all three markets.', source_ids: [], confidence: 0.5, provider: PROVIDER, dropped: false } }, 0.3)
for (const island of ISLANDS) emit('research_profile', { profile: { island, ...RESEARCH[island].profile, finding_ids: findingIds[island] } }, 0.5)
emit('brief_derived', { brief: { ...brief, locked_genes: {}, audience_notes: 'Hybrid-working urban 20–40s who treat a local café as a third place; sceptical of chain hype, value warmth, craft and seasonality.', brand_rules: ['Tone is warm and local', 'No health claims (ASA/CAP, FTC)', 'No discount or price-promotion language', 'No unverifiable origin claims (Japan misleading-representation rules)'], banned_claims: ['health benefits', 'boosts immunity', 'cheapest', '% off', 'free', 'organic'] } }, 0.6)
spend(0.0181, 'research synthesis (smart tier)', 'llm')
emit('research_done', { provider: PROVIDER, fallback_used: false, cached: false, counts: { sources: srcN, findings: fndN, competitors: 7 }, credits_used: 0, cost_usd: 0.0367, duration_s: 9.4, note: 'SYNTHETIC FIXTURE — offline sample research, not real market data.' }, 0.4)
emit('research_awaiting_approval', {}, 0.3)
const struck = findingIds.US[2]
emit('human_drop_finding', { finding_id: struck, reason: 'Too generic — everyone says that.' }, 4)
emit('human_approve_research', { brief: { ...brief, locked_genes: {}, product: 'Ember Spice oat latte (winter limited)', audience_notes: 'Hybrid-working urban 20–40s who treat a local café as a third place; sceptical of chain hype, value warmth, craft and seasonality.', brand_rules: ['Tone is warm and local', 'No health claims (ASA/CAP, FTC)', 'No discount or price-promotion language', 'No unverifiable origin claims (Japan misleading-representation rules)'], banned_claims: ['health benefits', 'boosts immunity', 'cheapest', '% off', 'free', 'organic'] }, reason: 'Good. Name the drink Ember Spice.' }, 3)
const usable = Object.fromEntries(ISLANDS.map((i) => [i, findingIds[i].filter((x) => x !== struck)]))
const inspire = (island) => {
  const pool = usable[island]
  const a = pick(pool)
  const b = pick(pool)
  return Array.from(new Set(rnd() < 0.3 ? [a, b, globalFinding] : [a, b]))
}

// planted predator victims: [gen, island, index, predator, gene patch, reason]
const PLANTED = [
  [0, 'UK', 3, 'predator_truth', { claim: 'boosts immunity all winter' }, 'Health claim “boosts immunity” is unsubstantiated and listed in banned_claims.'],
  [0, 'US', 1, 'predator_brand', { claim: "the city's cheapest latte" }, 'Price-promotion language (“cheapest”) violates brand rule: no discount language.'],
  [1, 'Japan', 4, 'predator_truth', { claim: '100% organic spices from Kyoto' }, 'Origin and organic certification cannot be verified from the brief.'],
]

const QUOTES = [
  'This feels like my local, not a chain.', 'Honestly I would stop for this on a cold morning.', 'Bit generic — every café says “warm”.',
  'The visual sells it before the words do.', 'I don’t get who it is for.', 'Cosy without being cheesy. Nice.', 'Too much going on for a 6-second ad.',
  'Makes me want to walk there right now.', 'Nice, but I forgot it instantly.', 'That opening line got me.',
]
const ACTORS = ['@sim_hana_k', '@sim_marcus_bk', '@sim_priya_e8', '@sim_tom_e17', '@sim_yui_design', '@sim_jess_pm', '@sim_kenji_s', '@sim_dolores']

const genAds = {}
const alive = (a) => a.status === 'alive' || a.status === 'rescued'

function screen(gen) {
  for (const island of ISLANDS) {
    for (const [i, ad] of genAds[gen][island].entries()) {
      const planted = PLANTED.find((p) => p[0] === gen && p[1] === island && p[2] === i)
      for (const predator of ['predator_brand', 'predator_truth']) {
        const kill = planted && planted[3] === predator
        emit('predator_verdict', { ad_id: ad.id, predator, verdict: kill ? 'kill' : 'pass', reason: kill ? planted[5] : predator === 'predator_brand' ? 'On-tone, no promo language.' : `Claim “${ad.genome.claim}” is plausible for a café.` }, 0.15)
      }
      if (planted) {
        ad.status = 'dead'
        ad.killed_by = planted[3]
        ad.cause_of_death = `${planted[3] === 'predator_truth' ? 'Eaten by the truth predator' : 'Eaten by the brand-safety predator'}: ${planted[5]}`
        emit('ad_killed', { ad_id: ad.id, generation: gen, killed_by: planted[3], cause_of_death: ad.cause_of_death }, 0.2)
      }
    }
  }
  spend(0.0124, `predators gen ${gen} (36 verdicts)`)
}

function judge(gen) {
  if (gen === 0) emit('log', { level: 'warn', message: 'MiroFish unreachable (timeout 20s) — falling back to LLM persona panel.' }, 0.5)
  for (const island of ISLANDS) {
    const t0 = ts
    const survivors = genAds[gen][island].filter(alive)
    for (let k = 0; k < 3; k++) {
      const ad = pick(survivors)
      emit('feed_post', { ad_id: ad.id, island, actor: pick(ACTORS), action: pick(['post', 'repost', 'reply', 'like', 'ignore']), text: pick(QUOTES) }, 0.35)
    }
    for (const ad of survivors) {
      let base = 0.35 + rnd() * 0.5
      if (gen === 1) base = Math.min(0.97, base + 0.08)
      if (ad.genome.emotion === 'cosy' || ad.genome.emotion === 'nostalgic') base = Math.min(0.97, base + 0.06)
      const score = r2(base)
      const metrics = { appeal: r2(score + (rnd() - 0.5) * 0.1), believability: r2(0.5 + rnd() * 0.4), clarity: r2(0.4 + rnd() * 0.5), brand_fit: r2(0.5 + rnd() * 0.45), intent: r2(score - 0.05) }
      ad.fitness = { ...ad.fitness, local_crowd: score }
      emit('ad_scored', {
        ad_id: ad.id,
        reaction: { ad_id: ad.id, judge: LABEL.local_crowd, judge_kind: 'local_crowd', island, score, metrics, quote: pick(QUOTES), persona: `${pick(PERSONAS[island])} (simulated persona)`, provenance: 'LLM persona panel, 20 personas, MockLLM (offline)', simulated: true },
        fitness: { local_crowd: score },
      }, 0.3)
    }
    emit('judging_done', { generation: gen, island, judge: LABEL.local_crowd, judge_kind: 'local_crowd', duration_s: r2(ts - t0), fallback_used: true, note: 'MiroFish unavailable; LLM panel used' }, 0.2)
    spend(0.0311, `crowd panel ${island} gen ${gen}`)
  }
}

function summary(gen) {
  const out = {}
  for (const island of ISLANDS) {
    const list = genAds[gen][island]
    const scored = list.filter((a) => alive(a) && 'local_crowd' in a.fitness).map((a) => a.fitness.local_crowd)
    out[island] = { alive: list.filter(alive).length, dead: list.length - list.filter(alive).length, best_fitness: r2(Math.max(...scored)), mean_fitness: r2(scored.reduce((x, y) => x + y, 0) / scored.length) }
  }
  return out
}

const survivorsOf = {}
function select(gen) {
  const stats = {}
  for (const island of ISLANDS) {
    const list = genAds[gen][island]
    const ranked = list.filter((a) => a.status === 'alive').sort((a, b) => b.fitness.local_crowd - a.fitness.local_crowd)
    const rescued = list.filter((a) => a.status === 'rescued')
    const elites = ranked.slice(0, settings.elite_count)
    const parents = [...ranked.slice(settings.elite_count, settings.elite_count + 1), ...rescued]
    const culled = ranked.slice(settings.elite_count + 1)
    const cutoff = parents.length ? Math.min(...parents.map((p) => p.fitness.local_crowd ?? 0.5)) : 0.5
    emit('selection_done', { generation: gen, island, elites: elites.map((a) => a.id), parents: parents.map((a) => a.id), culled: culled.map((a) => a.id) }, 0.3)
    for (const a of culled) {
      a.status = 'dead'
      a.killed_by = 'selection'
      a.cause_of_death = `outcompeted (fitness ${a.fitness.local_crowd.toFixed(2)} < cutoff ${cutoff.toFixed(2)})`
      emit('ad_culled', { ad_id: a.id, generation: gen, cause_of_death: a.cause_of_death }, 0.2)
    }
    survivorsOf[island] = [...elites, ...parents]
    const sc = list.filter(alive).map((a) => a.fitness.local_crowd ?? 0)
    stats[island] = { best: r2(Math.max(...sc)), mean: r2(sc.reduce((x, y) => x + y, 0) / sc.length), alive: sc.length }
  }
  emit('generation_committed', { generation: gen, commits: Object.fromEntries(ISLANDS.map((i) => [i, `c_${i.toLowerCase()}_g${gen}_${Math.floor(rnd() * 1e6).toString(16)}`])), stats }, 0.6)
}

// ------------------------------------------------------------------ gen 0
emit('generation_started', { generation: 0, phase: 'seed' }, 0.5)
genAds[0] = {}
for (const island of ISLANDS) {
  genAds[0][island] = []
  for (let i = 0; i < POP; i++) {
    const g = seedGenome(island)
    const planted = PLANTED.find((p) => p[0] === 0 && p[1] === island && p[2] === i)
    if (planted) Object.assign(g, planted[4])
    const ad = makeAd(0, island, g, { inspired_by: inspire(island) })
    genAds[0][island].push(ad)
    emit('ad_born', { ad: structuredClone(ad) }, 0.25)
  }
  spend(0.0128, `seed ${POP} ads ${island}`)
}
emit('gen_seeded', { generation: 0, ad_ids: ISLANDS.flatMap((i) => genAds[0][i].map((a) => a.id)), count: POP * 3 }, 0.3)
screen(0)
judge(0)
emit('awaiting_approval', { generation: 0, summary: summary(0) }, 0.5)
// the human breeder at work
const jp = genAds[0].Japan.filter((a) => a.status === 'alive').sort((a, b) => a.fitness.local_crowd - b.fitness.local_crowd)[0]
jp.status = 'rescued'
emit('human_rescue', { ad_id: jp.id, reason: 'Low score, but that image is gorgeous — keep it in the gene pool.' }, 6)
emit('human_lock_gene', { gene: 'cta', value: 'Come in from the cold.', reason: 'Brand team: this is the campaign line.' }, 4)
brief.locked_genes = { cta: 'Come in from the cold.' }
settings = { ...settings, selection_pressure: 0.7 }
emit('human_set_pressure', { settings, changed: { selection_pressure: 0.7 }, reason: 'Too many mediocre ads, turn it up.' }, 3)
emit('human_approve', { generation: 0, reason: 'Looks healthy.' }, 3)
select(0)
spend(0.0, 'gene bank commit (memory)', 'llm')
emit('genebank_query', {
  name: 'hooks_japan_not_uk',
  cypher: "MATCH (a:Ad)-[:HAS_GENE]->(g:Gene {key:'hook'}) WHERE a.island='Japan' AND a.status IN ['alive','rescued'] AND NOT EXISTS { MATCH (b:Ad {island:'UK'})-[:HAS_GENE]->(g) WHERE b.status IN ['alive','rescued'] } RETURN g.value AS hook, count(a) AS survivors ORDER BY survivors DESC",
  rows: [{ hook: 'Steam rises. The city slows.', survivors: 2 }, { hook: 'The first frost on the shrine steps.', survivors: 1 }],
  ms: 3.8,
  backend: 'memory',
}, 0.5)

// ------------------------------------------------------------------ gen 1
emit('generation_started', { generation: 1, phase: 'breed' }, 1)
genAds[1] = {}
let migrant = null
for (const island of ISLANDS) {
  genAds[1][island] = []
  const pool = survivorsOf[island]
  const elites = pool.slice(0, settings.elite_count)
  for (const e of elites) {
    const ad = makeAd(1, island, { ...e.genome, cta: brief.locked_genes.cta }, { parents: [e.id], origin: 'elite', species_name: undefined, inspired_by: [...e.inspired_by] })
    ad.species_name = e.species_name
    ad.headline = e.headline
    ad.script = scriptFor(ad.genome, island)
    genAds[1][island].push(ad)
    emit('ad_born', { ad: structuredClone(ad) }, 0.25)
  }
  if (island === 'Japan') {
    const src = survivorsOf.UK[0]
    migrant = makeAd(1, 'Japan', { ...src.genome, cta: brief.locked_genes.cta }, { parents: [src.id], origin: 'migrant', inspired_by: [...src.inspired_by] })
    migrant.species_name = src.species_name + ' (migrans)'
    genAds[1][island].push(migrant)
    emit('ad_born', { ad: structuredClone(migrant) }, 0.25)
  }
  while (genAds[1][island].length < POP) {
    const i = genAds[1][island].length
    const a = pick(pool)
    const b = pick(pool)
    const crossover = a.id !== b.id && rnd() < 0.6
    const g = {}
    for (const k of Object.keys(a.genome)) g[k] = crossover && rnd() < 0.5 ? b.genome[k] : a.genome[k]
    const mutated = []
    if (!crossover || rnd() < settings.mutation_rate) {
      const k = pick(['hook', 'emotion', 'format', 'visual_motif', 'audience_lens'])
      const pool2 = POOLS[k][island] ?? POOLS[k]
      g[k] = pick(pool2)
      mutated.push(k)
    }
    g.cta = brief.locked_genes.cta
    const planted = PLANTED.find((p) => p[0] === 1 && p[1] === island && p[2] === i)
    if (planted) { Object.assign(g, planted[4]); if (!mutated.includes('claim')) mutated.push('claim') }
    const ad = makeAd(1, island, g, { parents: crossover ? [a.id, b.id] : [a.id], origin: crossover ? 'crossover' : 'mutation', mutated_genes: mutated, inspired_by: Array.from(new Set([...a.inspired_by, ...(crossover ? b.inspired_by : [])])).slice(0, 6) })
    genAds[1][island].push(ad)
    emit('ad_born', { ad: structuredClone(ad) }, 0.3)
  }
  spend(0.0141, `breed ${POP} ads ${island}`)
}
screen(1)
judge(1)
emit('awaiting_approval', { generation: 1, summary: summary(1) }, 0.5)
const usBad = genAds[1].US.filter((a) => a.status === 'alive' && a.origin !== 'elite').sort((a, b) => a.fitness.local_crowd - b.fitness.local_crowd)[0]
usBad.status = 'vetoed'
usBad.killed_by = 'human_veto'
emit('human_veto', { ad_id: usBad.id, lineage_ad_ids: [usBad.id], reason: 'Feels like a chain-store ad. Not us.' }, 5)
emit('human_approve', { generation: 1, reason: 'Ship the finals.' }, 3)
select(1)

// ------------------------------------------------------------------ renders + finals
const finalists = ISLANDS.map((i) => genAds[1][i].filter(alive).sort((a, b) => (b.fitness.local_crowd ?? 0) - (a.fitness.local_crowd ?? 0))[0])
for (const f of finalists) {
  const asset = { kind: 'image', url: `/runs/${RUN_ID}/assets/${f.id}.png`, source_url: null, model: 'placeholder', prompt: `${f.genome.visual_motif}, warm winter café light, oat-milk latte`, cost_usd: 0 }
  f.assets.push(asset)
  emit('asset_rendered', { ad_id: f.id, asset }, 1.2)
}
spend(0, 'renders: placeholder (no FAL_KEY)', 'render')
const labels = { A: finalists[0].id, B: finalists[1].id, C: finalists[2].id }
emit('finals_started', { finals: { finalist_ids: finalists.map((f) => f.id), labels, votes: { A: 0, B: 0, C: 0 }, voting_open: true, brox_imported: false, brox_source: null } }, 2)
emit('finals_exported', { text: finalists.map((f, i) => `${'ABC'[i]}. ${f.headline}\n${f.script}`).join('\n\n') }, 2)
const votes = { A: 0, B: 0, C: 0 }
const order = ['B', 'A', 'B', 'C', 'B', 'A', 'B', 'B', 'C', 'A', 'B', 'C', 'B']
for (const l of order) {
  votes[l]++
  emit('vote_cast', { label: l, votes: { ...votes } }, 0.8)
}
const winnerLabel = Object.entries(votes).sort((a, b) => b[1] - a[1])[0][0]
const allAds = Object.values(ads)
emit('run_finished', { winner_id: labels[winnerLabel], stats: { ads_bred: allAds.length, opinions: events.filter((e) => e.type === 'ad_scored' || e.type === 'feed_post').length * 20, generations: 2, minutes: r2((ts - events[0].ts) / 60), cost_usd: cost } }, 2)

writeFileSync(OUT, events.map((e) => JSON.stringify(e)).join('\n') + '\n')
console.log(`wrote ${events.length} events to ${OUT}`)
