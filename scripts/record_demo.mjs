#!/usr/bin/env node
// Automated, read-only screen recording of the Darwin Studio demo (<= 2:00).
//
//   cd .scratch/rec && npm i playwright@1.66.0      # matches cached chromium build 1259
//   NODE_PATH=.scratch/rec/node_modules node scripts/record_demo.mjs --run <run_id> \
//       [--prior-runs] [--base http://localhost:8000] [--out demo/darwin_studio_demo.mp4]
//
// Safety: every non-GET request is aborted at the network layer, so the video can never
// mutate a run (no votes, no queries recorded, no breeder actions). Only page navigation,
// hovering, scrolling, opening the ad / winner pop-ups and playing the existing video.
// Never clicks "Make the video" or any action button.
import { createRequire } from 'node:module'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
let chromium
try {
  ;({ chromium } = require('playwright'))
} catch {
  ;({ chromium } = require(path.join(ROOT, '.scratch/rec/node_modules/playwright')))
}

// ---------- args
const argv = process.argv.slice(2)
const arg = (k, d) => {
  const i = argv.indexOf(k)
  if (i < 0) return d
  const v = argv[i + 1]
  return v && !v.startsWith('--') ? v : true
}
const RUN = arg('--run')
if (!RUN || RUN === true) {
  console.error('usage: record_demo.mjs --run <run_id> [--prior-runs] [--base URL] [--out file.mp4]')
  process.exit(2)
}
// --dev: test the beats against the built-in /dev fixture instead of /run/<id> (not for the real take)
const RP = arg('--dev', false) ? '/dev' : `/run/${RUN}`
const PRIOR_RUNS = !!arg('--prior-runs', false) // gene bank: show the whole bank (all runs) instead of this idea only
const BASE = (typeof arg('--base') === 'string' ? arg('--base') : 'http://localhost:8000').replace(/\/$/, '')
const OUT = path.resolve(typeof arg('--out') === 'string' ? arg('--out') : path.join(ROOT, 'demo/darwin_studio_demo.mp4'))
const IDEA_FALLBACK = 'TuringDB: a fast graph database with git-like versioning, for engineers building AI agents and analytics on connected data'
const REPO = typeof arg('--repo') === 'string' ? arg('--repo') : 'github.com/NoahOksuz/darwin-studio'
const MAX_S = 119.5

const W = 1920
const H = 1080
const VID_DIR = path.join(ROOT, 'demo/.raw')
fs.mkdirSync(VID_DIR, { recursive: true })
fs.mkdirSync(path.dirname(OUT), { recursive: true })

// ---------- injected overlay: cursor dot, click ripple, lower-third captions, title card
const OVERLAY = () => {
  const css = `
  #__cur{position:fixed;left:0;top:0;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;
    background:rgba(109,74,255,.85);border:2px solid #fff;box-shadow:0 2px 10px rgba(0,0,0,.35);
    z-index:2147483647;pointer-events:none;transition:transform .12s ease}
  .__rip{position:fixed;width:20px;height:20px;margin:-10px 0 0 -10px;border-radius:50%;border:3px solid #6D4AFF;
    z-index:2147483646;pointer-events:none;animation:__rip .6s ease-out forwards}
  @keyframes __rip{from{transform:scale(1);opacity:1}to{transform:scale(4.2);opacity:0}}
  #__cap{position:fixed;left:64px;bottom:56px;max-width:1240px;z-index:2147483645;pointer-events:none;
    background:#FBF7EE;border-left:8px solid #6D4AFF;border-radius:6px;padding:20px 30px 22px;
    box-shadow:0 12px 40px rgba(20,10,60,.28);opacity:0;transform:translateY(16px);
    transition:opacity .45s ease,transform .45s ease}
  #__cap.on{opacity:1;transform:none}
  #__cap .k{font:600 15px/1 Inter,system-ui,sans-serif;letter-spacing:.14em;text-transform:uppercase;color:#6D4AFF;margin-bottom:10px}
  #__cap .t{font:500 38px/1.18 Newsreader,Georgia,serif;color:#1d1830}
  #__cap .s{font:400 20px/1.35 Inter,system-ui,sans-serif;color:#57506b;margin-top:8px}
  #__card{position:fixed;inset:0;z-index:2147483644;background:#FBF7EE;display:flex;flex-direction:column;
    align-items:center;justify-content:center;text-align:center;opacity:0;transition:opacity .6s ease;pointer-events:none}
  #__card.on{opacity:1}
  #__card .a{font:500 104px/1.05 Newsreader,Georgia,serif;color:#1d1830}
  #__card .b{font:italic 400 52px/1.2 Newsreader,Georgia,serif;color:#6D4AFF;margin-top:28px;max-width:1500px}
  #__card .c{font:500 24px/1 Inter,system-ui,sans-serif;color:#57506b;margin-top:56px;letter-spacing:.04em}
  `
  const boot = () => {
    if (document.getElementById('__cur')) return
    const st = document.createElement('style')
    st.textContent = css
    document.documentElement.appendChild(st)
    const cur = document.createElement('div')
    cur.id = '__cur'
    const p = window.__curPos || { x: 960, y: 540 }
    cur.style.left = p.x + 'px'
    cur.style.top = p.y + 'px'
    document.documentElement.appendChild(cur)
    const cap = document.createElement('div')
    cap.id = '__cap'
    cap.innerHTML = '<div class="k"></div><div class="t"></div><div class="s"></div>'
    document.documentElement.appendChild(cap)
    const card = document.createElement('div')
    card.id = '__card'
    card.innerHTML = '<div class="a"></div><div class="b"></div><div class="c"></div>'
    document.documentElement.appendChild(card)
  }
  window.addEventListener(
    'mousemove',
    (e) => {
      const c = document.getElementById('__cur')
      if (c) {
        c.style.left = e.clientX + 'px'
        c.style.top = e.clientY + 'px'
      }
    },
    true,
  )
  window.addEventListener(
    'mousedown',
    (e) => {
      const c = document.getElementById('__cur')
      if (c) c.style.transform = 'scale(.75)'
      const r = document.createElement('div')
      r.className = '__rip'
      r.style.left = e.clientX + 'px'
      r.style.top = e.clientY + 'px'
      document.documentElement.appendChild(r)
      setTimeout(() => r.remove(), 700)
    },
    true,
  )
  window.addEventListener('mouseup', () => {
    const c = document.getElementById('__cur')
    if (c) c.style.transform = ''
  }, true)
  window.__caption = (k, t, s) => {
    boot()
    const cap = document.getElementById('__cap')
    if (!t) return cap.classList.remove('on')
    cap.querySelector('.k').textContent = k || ''
    cap.querySelector('.t').textContent = t
    cap.querySelector('.s').textContent = s || ''
    cap.querySelector('.s').style.display = s ? '' : 'none'
    cap.classList.add('on')
  }
  window.__card = (a, b, c) => {
    boot()
    const el = document.getElementById('__card')
    if (!a) return el.classList.remove('on')
    el.querySelector('.a').textContent = a
    el.querySelector('.b').textContent = b || ''
    el.querySelector('.c').textContent = c || ''
    el.classList.add('on')
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot)
  else boot()
}

// ---------- helpers
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let page
let mouse = { x: 960, y: 540 }
const T0 = Date.now()
const log = (...a) => console.log(`[${((Date.now() - T0) / 1000).toFixed(1)}s]`, ...a)

async function moveTo(x, y, ms = 700) {
  const steps = Math.max(8, Math.round(ms / 16))
  const sx = mouse.x
  const sy = mouse.y
  for (let i = 1; i <= steps; i++) {
    const t = i / steps
    const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2
    await page.mouse.move(sx + (x - sx) * e, sy + (y - sy) * e)
    await sleep(ms / steps)
  }
  mouse = { x, y }
  await page.evaluate((p) => (window.__curPos = p), mouse).catch(() => {})
}
async function boxOf(loc) {
  try {
    await loc.first().scrollIntoViewIfNeeded({ timeout: 1200 })
    return await loc.first().boundingBox({ timeout: 1000 })
  } catch {
    return null
  }
}
async function hover(loc, ms = 700) {
  const b = await boxOf(loc)
  if (!b) return false
  await moveTo(b.x + b.width / 2, b.y + Math.min(b.height / 2, 40), ms)
  return true
}
async function click(loc, ms = 700) {
  if (!(await hover(loc, ms))) return false
  await sleep(150)
  await page.mouse.down()
  await sleep(90)
  await page.mouse.up()
  return true
}
async function caption(k, t, s) {
  await page.evaluate(([k, t, s]) => window.__caption && window.__caption(k, t, s), [k, t, s]).catch(() => {})
}
async function card(a, b, c) {
  await page.evaluate(([a, b, c]) => window.__card && window.__card(a, b, c), [a, b, c]).catch(() => {})
}
/** smooth-scroll the main scroller (document or the biggest overflow container) by dy px over ms */
async function scrollBy(dy, ms = 1500, sel = null) {
  await page
    .evaluate(
      ([dy, ms, sel]) =>
        new Promise((done) => {
          let el = sel ? document.querySelector(sel) : null
          if (!el) {
            const se = document.scrollingElement
            if (se && se.scrollHeight > se.clientHeight + 40) el = se
            else {
              let best = null
              let area = 0
              for (const e of document.querySelectorAll('*')) {
                const cs = getComputedStyle(e)
                if (!/(auto|scroll)/.test(cs.overflowY) || e.scrollHeight <= e.clientHeight + 40) continue
                const a = e.clientWidth * e.clientHeight
                if (a > area) (area = a), (best = e)
              }
              el = best || se
            }
          }
          const from = el.scrollTop
          const to = Math.max(0, Math.min(from + dy, el.scrollHeight - el.clientHeight))
          const t0 = performance.now()
          const step = (now) => {
            const t = Math.min(1, (now - t0) / ms)
            const e = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2
            el.scrollTop = from + (to - from) * e
            t < 1 ? requestAnimationFrame(step) : done()
          }
          requestAnimationFrame(step)
        }),
      [dy, ms, sel],
    )
    .catch(() => {})
}
async function scrollTop() {
  await page
    .evaluate(() => {
      document.scrollingElement && (document.scrollingElement.scrollTop = 0)
      for (const e of document.querySelectorAll('*')) if (e.scrollTop) e.scrollTop = 0
    })
    .catch(() => {})
}
async function go(url, wait = 'networkidle') {
  await page.goto(BASE + url, { waitUntil: 'domcontentloaded' })
  await page.waitForLoadState(wait, { timeout: 6000 }).catch(() => {})
  await page.evaluate(() => document.fonts && document.fonts.ready).catch(() => {})
}
/** client-side tab switch: click the tab link in the run top bar */
async function tab(label, ms = 600) {
  const ok = await click(page.locator('nav.tabs a', { hasText: new RegExp(`^${label}$`) }), ms)
  await sleep(700)
  return ok
}
/** keep each beat on its own clock so the total length is predictable */
async function until(beatStart, s) {
  const left = beatStart + s * 1000 - Date.now()
  if (left > 0) await sleep(left)
}

// ---------- main
const browser = await chromium.launch({ args: ['--hide-scrollbars', '--font-render-hinting=none'] })
const context = await browser.newContext({
  viewport: { width: W, height: H },
  deviceScaleFactor: 1,
  recordVideo: { dir: VID_DIR, size: { width: W, height: H } },
})
await context.addInitScript(OVERLAY)
// read-only guarantee: abort anything that is not a GET/HEAD (votes, queries, breeder actions, run creation)
const blocked = []
await context.route('**/*', (route) => {
  const m = route.request().method()
  if (m === 'GET' || m === 'HEAD' || m === 'OPTIONS') return route.continue()
  blocked.push(`${m} ${route.request().url()}`)
  return route.abort()
})
page = await context.newPage()
const tStart = Date.now()

let idea = IDEA_FALLBACK
try {
  const r = await (await fetch(`${BASE}/api/runs/${RUN}/state`)).json()
  idea = r?.brief?.idea || r?.run?.brief?.idea || idea
} catch {}

// Beat 1 — landing (~6 s)
await go('/')
await sleep(400)
const leadIn = (Date.now() - tStart) / 1000 // everything before this is a blank page: trimmed
let b = Date.now()
log('landing')
await moveTo(700, 520, 500)
await caption('Darwin Studio', "We don't generate an ad. We breed one.", 'Ads compete, the weak die, survivors breed — then the winner becomes a 20-second video.')
await sleep(2200)
await scrollBy(1000, 1800)
await until(b, 6)

// Beat 2 — /new, type the idea, do not submit (~7 s)
b = Date.now()
log('new')
await go('/new')
await caption('Step 1', 'One idea in — that is the only input', 'Typed here, not submitted. From here the run is hands-free.')
const ta = page.locator('textarea').first()
if (await click(ta, 600)) {
  await ta.fill('').catch(() => {})
  await page.keyboard.type(idea, { delay: 14 })
}
await until(b, 7)

// Beat 3 — replay burst, evolution at 20x (~6 s)
b = Date.now()
log('replay')
await go(`/replay/${RUN}/wall?speed=20`, 'domcontentloaded')
await caption('Replay ×20', 'Research → 3 generations → finals → scripts → voice → video', 'A recorded run replayed from its event log, read-only.')
await sleep(2200)
await scrollBy(500, 1600)
await until(b, 6)

// Beat 4 — research (~8 s)
b = Date.now()
log('research')
await go(`${RP}/research`)
await caption('Research', 'The agents research the market (Firecrawl)', 'Real sources are read, cited and written into the TuringDB gene bank, with lessons from earlier runs.')
await sleep(1800)
await scrollBy(650, 1800)
await sleep(1000)
await scrollBy(650, 1800)
await until(b, 8)

// Beat 5 — crowd room, hover two people (~9 s)
b = Date.now()
log('crowd')
await scrollTop()
await tab('Crowd')
await caption('The crowd', 'Digital twins per market — simulated, stored as TuringDB nodes', 'AI personas, not real people, labelled SIM everywhere. They are reused across runs.')
await sleep(1200)
{
  // pick two figures in the upper half of the room (clear of the caption), left and right;
  // positions are re-read right before and after each move (the room can still be settling)
  const ptOf = (i) =>
    page
      .evaluate((i) => {
        const g = document.querySelectorAll('.crowd-room g.stick')[i]
        const r = g && g.querySelector('rect.hit').getBoundingClientRect()
        return r && r.width ? { x: r.left + r.width / 2, y: r.top + r.height * 0.45 } : null
      }, i)
      .catch(() => null)
  const idx = await page
    .evaluate(() =>
      [...document.querySelectorAll('.crowd-room g.stick rect.hit')]
        .map((r, i) => ({ i, r: r.getBoundingClientRect() }))
        .filter(({ r }) => r.width && r.top > 300 && r.bottom < 720)
        .sort((a, b) => a.r.left - b.r.left)
        .map(({ i }) => i),
    )
    .catch(() => [])
  if (idx.length) {
    for (const i of [idx[Math.floor(idx.length * 0.25)], idx[Math.floor(idx.length * 0.7)]]) {
      let p = await ptOf(i)
      if (!p) continue
      await moveTo(p.x, p.y, 900)
      p = (await ptOf(i)) || p
      await page.mouse.move(p.x, p.y)
      mouse = p
      await sleep(2300)
    }
  } else await scrollBy(600, 2000)
}
await until(b, 9)

// Beat 6 — wall + one ad modal (~10 s)
b = Date.now()
log('wall')
await moveTo(960, 300, 300)
await tab('Wall')
await caption('Selection', 'Predators kill rule-breakers · crowd + Jev judge · survivors breed', 'Jev is an independent AI judge. A human breeder can veto, rescue and approve.')
await sleep(1200)
const cards = page.locator('.cards .card')
if (await click(cards.nth(0), 600)) {
  await sleep(900)
  await caption('Every ad has a genome', 'Its genes, crowd vs Jev scores, and what inspired it', null)
  await moveTo(1200, 600, 500)
  await scrollBy(500, 1600, '.modal')
  await sleep(1200)
  await page.keyboard.press('Escape').catch(() => {})
  if (await page.locator('.modal').count()) await click(page.locator('.modal .close'), 400)
}
await until(b, 10)

// Beat 7 — lineage + quality chart (~7 s)
b = Date.now()
log('tree')
await page.locator('.modal').count().then((n) => n && page.mouse.click(30, 1050)).catch(() => {})
await tab('Lineage')
await caption('Lineage', 'Quality climbs across generations', 'The family tree of every ad, and the best score per generation.')
await sleep(1200)
const chart = page.locator('svg.chart')
if (await boxOf(chart)) {
  await hover(chart, 600)
  await sleep(900)
  await moveTo(mouse.x + 300, mouse.y - 40, 1400)
} else await scrollBy(700, 2000)
await until(b, 7)

// Beat 8 — islands world map, click UK, back (~9 s)
b = Date.now()
log('islands')
await scrollTop()
await tab('Islands')
await caption('Islands', 'Same brief, different cultures — species evolve apart', 'Each market is an island; the best ideas migrate between them.')
await sleep(1100)
{
  const pins = page.locator('g.im-pin')
  let uk = pins.filter({ hasText: /^\s*(UK|United Kingdom)/ })
  if (!(await uk.count().catch(() => 0))) uk = pins
  if (await uk.count().catch(() => 0)) {
    await hover(uk.first().locator('circle'), 900)
    await sleep(700)
    if (await click(uk.first().locator('circle'), 200)) {
      await sleep(2200)
      const back = page.locator('button', { hasText: '← World' })
      if (await boxOf(back)) {
        await click(back, 700)
        await sleep(800)
      }
    }
  } else await scrollBy(500, 1800)
}
await until(b, 9)

// Beat 9 — gene bank graph (~9 s)
b = Date.now()
log('genebank')
await scrollTop()
await tab('Gene bank')
await caption('Memory', 'Every run feeds one TuringDB graph — the next idea starts smarter', "Ideas, lessons, twins and ads as nodes. Evolution forgets. Our studio doesn't.")
if (PRIOR_RUNS) {
  const allBtn = page.locator('button.sm', { hasText: /^(all|All|All runs|whole bank)/ })
  if (await allBtn.count()) await click(allBtn, 600) // scope toggle: a GET, not a query
}
await sleep(1500)
await moveTo(900, 520, 1000)
await moveTo(1150, 600, 1000)
await sleep(500)
// the named query panel (running it is a POST, so only hover its button)
const q = page.locator('button', { hasText: 'Run crowd_vs_jev' })
if (await boxOf(q)) {
  await hover(q, 700)
  await sleep(900)
}
await until(b, 9)

// Beat 10 — scripts: ten ways to say it, the chosen one, timeline + ElevenLabs voice (~13 s)
b = Date.now()
log('scripts')
await scrollTop()
await tab('Scripts')
await caption('Scripts', 'Ten ways to say it — written by Claude, ranked by the twins + Jev', 'The best is chosen and given a matched ElevenLabs voice. All scores are simulated.')
await sleep(1600)
{
  const chosen = page.locator('.scr-card.chosen')
  const anyCard = page.locator('.scr-card')
  const target = (await chosen.count().catch(() => 0)) ? chosen : anyCard
  if (await click(target.first(), 800)) {
    await sleep(1200)
    const blks = page.locator('.scr-detail .scr-tl-blk')
    const nb = await blks.count().catch(() => 0)
    if (nb) {
      await caption('The chosen script', 'Scene by scene: shots, on-screen text and the voice-over', null)
      for (let i = 0; i < Math.min(nb, 2); i++) {
        await hover(blks.nth(i), 600)
        await sleep(900)
      }
    }
    const voice = page.locator('.scr-detail .scr-voice')
    if (await boxOf(voice)) {
      await caption('The voice', 'Voice by ElevenLabs, matched to the script’s voice brief', null)
      await hover(voice, 800)
      await sleep(2000)
    }
  } else await scrollBy(500, 1800)
}
await until(b, 13)

// Beat 11 — finals podium, then #1 → the pop-up with the 20 s video playing (~18 s)
b = Date.now()
log('finals')
await scrollTop()
await tab('Finals')
await caption('Finals', 'The podium — three finalists, #1 in the centre', 'Ranked by the simulated crowd and Jev; the room can vote too.')
await sleep(2200)
let opened = false
{
  const first = page.locator('.podium-card.first')
  if (await click(first, 900)) opened = true
  else {
    // no podium yet: fall back to /winner, which opens the current leader if there is one
    await go(`${RP}/winner`, 'domcontentloaded')
    await sleep(1500)
    opened = !!(await page.locator('.modal').count().catch(() => 0))
  }
}
if (opened && (await page.locator('.modal').count().catch(() => 0))) {
  await sleep(900)
  await caption('The winner', 'The whole idea — and its 20-second video', 'Video by fal · script by Claude · voice by ElevenLabs. AI-generated, labelled as such.')
  const vid = page.locator('.modal video')
  if (await vid.count().catch(() => 0)) {
    // bring the video into view inside the modal, then play it (no audio track in the recording)
    await vid.first().evaluate((v) => v.scrollIntoView({ behavior: 'smooth', block: 'center' })).catch(() => {})
    await sleep(900)
    const from = page.locator('.modal .winner-video .small', { hasText: 'From script' })
    if (await boxOf(from)) {
      await hover(from, 700)
      await sleep(1000)
    }
    await vid.first().evaluate((v) => { v.muted = true; v.currentTime = 0; return v.play().catch(() => {}) }).catch(() => {})
    await hover(vid, 800)
    // ~10 s of playback, shortened if earlier beats ran long so the title card still fits
    const used = (Date.now() - tStart) / 1000 - leadIn
    await sleep(Math.max(5000, Math.min(10000, (MAX_S - 6 - used) * 1000)))
  } else {
    await scrollBy(600, 2000, '.modal')
    await sleep(2500)
  }
} else await sleep(2000)
await until(b, 17)

// Beat 12 — closing title card
log('card')
await caption(null)
await page.evaluate(() => { const c = document.getElementById('__cur'); if (c) c.style.display = 'none' }).catch(() => {})
await card('Darwin Studio', "We don't generate an ad, we breed one.", REPO)
const elapsed = (Date.now() - tStart) / 1000 - leadIn
if (elapsed > MAX_S - 5) log(`WARNING: ${elapsed.toFixed(1)}s before the title card; the card will be cut short`)
await sleep(Math.max(2500, Math.min(5200, (MAX_S - 0.5 - elapsed) * 1000)))

const video = page.video()
await context.close()
await browser.close()
const webm = await video.path()
if (blocked.length) log('blocked non-GET requests (good, nothing mutated):', blocked)

// ---------- encode: trim blank lead-in, H.264 yuv420p, faststart, <= 2:00
const ss = Math.max(0, leadIn - 0.1).toFixed(2)
execFileSync(
  '/usr/bin/ffmpeg',
  ['-y', '-loglevel', 'error', '-ss', ss, '-i', webm, '-t', String(MAX_S), '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-r', '30', '-movflags', '+faststart', '-an', OUT],
  { stdio: 'inherit' },
)
const keep = path.join(path.dirname(OUT), path.basename(OUT, '.mp4') + '.webm')
fs.renameSync(webm, keep)
const dur = execFileSync('/usr/bin/ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', OUT]).toString().trim()
log(`done: ${OUT}  duration ${Number(dur).toFixed(1)}s  size ${(fs.statSync(OUT).size / 1e6).toFixed(1)} MB  (lead-in trimmed ${ss}s; raw ${keep})`)
