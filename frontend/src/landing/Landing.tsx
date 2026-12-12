import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import '../design/tokens.css';
import './landing.css';
import { HERO_HELIX, STEPS_HELIX } from './assets/helix';
import { SAMPLE_RUN } from './sampleRun';
import type { Reaction, RunData } from './sampleRun';

/* ------------------------------------------------------------------ helpers */

type Tab = 'brief' | 'live' | 'lineage' | 'crowd' | 'ads' | 'home';
const TABS: { id: Tab; label: string; path: string }[] = [
  { id: 'brief', label: 'New brief', path: 'runs/new' },
  { id: 'live', label: 'Live run', path: 'live' },
  { id: 'lineage', label: 'Lineage', path: 'lineage' },
  { id: 'crowd', label: 'Crowd', path: 'crowd' },
  { id: 'ads', label: 'Ads', path: 'ads' },
  { id: 'home', label: 'Take it home', path: 'take-home' },
];

const WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen', 'Twenty'];
const word = (n: number) => WORDS[n] ?? String(n);

/** 0.81 -> ".81" (the reference's score style). */
const sc = (v: number) => (v >= 1 ? v.toFixed(2) : '.' + String(Math.round(v * 100)).padStart(2, '0'));

const reduceMotion = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

function scrollToId(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: reduceMotion() ? 'auto' : 'smooth', block: 'start' });
}

function Finch({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="30 40 150 150" aria-hidden="true">
      <ellipse className="fv" cx="116" cy="136" rx="44" ry="34" />
      <circle className="fv" cx="96" cy="92" r="40" />
      <polygon className="fa" points="70,82 42,96 72,106" />
      <circle className="fe" cx="86" cy="86" r="5" />
    </svg>
  );
}

/* --------------------------------------------------------------- lineage */

const COL = 292; // 220px node + 72px for the helix connector
const PITCH = 58; // 40px node + 18px gap
const TOP = 9;

type NodeKind = 'win' | 'ink' | 'dead' | 'top';
interface TreeNode { gen: number; idea: number; x: number; cy: number; kind: NodeKind }
interface TreeEdge { x0: number; y0: number; x1: number; y1: number; kind: 'win' | 'ink' | 'dead' }

function layoutTree(run: RunData) {
  const R = run.rounds;
  const survivor = survivorIndex(run);
  const gens: number[][] = [];
  for (let g = 0; g <= R; g++) gens.push(run.ideas.map((_, i) => i).filter((i) => run.ideas[i].last_gen >= g));
  const cy = new Map<string, number>();
  const key = (g: number, i: number) => `${g}:${i}`;
  gens[0].forEach((i, k) => cy.set(key(0, i), TOP + 20 + k * PITCH));
  const edges: TreeEdge[] = [];
  for (let g = 1; g <= R; g++) {
    const prev = gens[g - 1];
    const adv = prev.map((i, k) => (run.ideas[i].last_gen >= g ? k : -1)).filter((k) => k >= 0);
    if (!adv.length) break;
    const groups = new Map<number, number[]>();
    prev.forEach((i, k) => {
      let parent = i;
      if (run.ideas[i].last_gen < g) {
        let best = adv[0];
        for (const a of adv) if (Math.abs(a - k) < Math.abs(best - k)) best = a;
        parent = prev[best];
      }
      if (!groups.has(parent)) groups.set(parent, []);
      groups.get(parent)!.push(i);
    });
    for (const [parent, kids] of groups) {
      const ys = kids.map((c) => cy.get(key(g - 1, c))!);
      const py = ys.reduce((a, b) => a + b, 0) / ys.length;
      cy.set(key(g, parent), py);
      kids.forEach((c, n) => {
        const dead = run.ideas[c].last_gen < g;
        edges.push({ x0: (g - 1) * COL + 220, y0: ys[n], x1: g * COL, y1: py, kind: dead ? 'dead' : c === survivor ? 'win' : 'ink' });
      });
    }
  }
  const nodes: TreeNode[] = [];
  gens.forEach((list, g) =>
    list.forEach((i) => {
      const y = cy.get(key(g, i));
      if (y === undefined) return;
      const kind: NodeKind = i === survivor ? (g === R ? 'top' : 'win') : run.ideas[i].last_gen === g ? 'dead' : 'ink';
      nodes.push({ gen: g, idea: i, x: g * COL, cy: y, kind });
    }),
  );
  const height = gens[0].length * PITCH;
  const width = R * COL + 260;
  return { gens, nodes, edges, height, width };
}

function survivorIndex(run: RunData) {
  let best = 0;
  run.ideas.forEach((d, i) => {
    if (d.last_gen > run.ideas[best].last_gen || (d.last_gen === run.ideas[best].last_gen && d.fitness > run.ideas[best].fitness)) best = i;
  });
  return best;
}

/** Two strands twisting along the straight line from child to parent, with rungs. */
function helixPaths(e: TreeEdge) {
  const dx = e.x1 - e.x0, dy = e.y1 - e.y0;
  const L = Math.hypot(dx, dy) || 1;
  const ux = dx / L, uy = dy / L, nx = -uy, ny = ux;
  const lambda = 28;
  const amp = (t: number) => 5.5 - 3 * t;
  const pt = (d: number, s: number) => {
    const t = d / L;
    const o = s * amp(t) * Math.cos((2 * Math.PI * d) / lambda);
    return [e.x0 + ux * d + nx * o, e.y0 + uy * d + ny * o] as const;
  };
  const strand = (s: number) => {
    let p = '';
    for (let d = 0; d <= L; d += 1.25) {
      const [x, y] = pt(Math.min(d, L), s);
      p += (p ? ' L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(1);
    }
    const [x, y] = pt(L, s);
    return p + ' L' + x.toFixed(1) + ' ' + y.toFixed(1);
  };
  const rungs: [number, number, number, number][] = [];
  for (let d = 2; d < L - 1; d += 4) {
    const [ax, ay] = pt(d, 1);
    const [bx, by] = pt(d, -1);
    rungs.push([ax, ay, bx, by]);
  }
  return { a: strand(1), b: strand(-1), rungs };
}

function Lineage({ run, selected, onSelect }: { run: RunData; selected: number | null; onSelect: (i: number) => void }) {
  const t = useMemo(() => layoutTree(run), [run]);
  const R = run.rounds;
  const label = (g: number) => (g === 0 ? 'Gen 0 · seeded' : g === R ? `Gen ${g} · survivor` : `Gen ${g}`);
  const nodeBtn = (n: TreeNode, positioned: boolean) => {
    const d = run.ideas[n.idea];
    return (
      <button
        key={`${n.gen}-${n.idea}`}
        type="button"
        className={'nd' + (n.kind === 'ink' ? '' : ' ' + n.kind)}
        style={positioned ? { left: n.x, top: n.cy - (n.kind === 'top' ? 28 : 20) } : undefined}
        aria-pressed={selected === n.idea}
        title={d.name}
        onClick={() => onSelect(n.idea)}
      >
        <span>{d.name}</span>
        <b>{sc(d.fitness)}</b>
      </button>
    );
  };
  return (
    <>
      <div className="treewrap scroll">
        <div className="gens" style={{ width: t.width }}>
          {t.gens.map((_, g) => (
            <span key={g} className={g === R ? 'w' : undefined} style={{ left: g * COL }}>
              {label(g)}
            </span>
          ))}
        </div>
        <div className="tree" style={{ height: t.height, width: t.width }}>
          <svg width={t.width} height={t.height} aria-hidden="true">
            {t.edges.map((e, k) => {
              const h = helixPaths(e);
              const rc = e.kind === 'dead' ? 'rd' : 'rv';
              return (
                <g key={k}>
                  {h.rungs.map(([a, b, c, d], j) => (
                    <line key={j} className={rc} x1={a.toFixed(1)} y1={b.toFixed(1)} x2={c.toFixed(1)} y2={d.toFixed(1)} />
                  ))}
                  <path className={e.kind === 'dead' ? 'sd' : 'sv'} d={h.b} />
                  <path className={e.kind === 'dead' ? 'sd' : e.kind === 'win' ? 'sa' : 'si'} d={h.a} />
                </g>
              );
            })}
          </svg>
          {t.nodes.map((n) => nodeBtn(n, true))}
        </div>
      </div>
      <div className="tlist">
        {t.gens.map((_, g) => (
          <div key={g} style={{ display: 'block' }}>
            <h5>{label(g)}</h5>
            <div>{t.nodes.filter((n) => n.gen === g).map((n) => nodeBtn(n, false))}</div>
          </div>
        ))}
      </div>
    </>
  );
}

/* ----------------------------------------------------------- crowd helix */

function CrowdHelix({ reactions }: { reactions: Reaction[] }) {
  const ref = useRef<SVGSVGElement>(null);
  const [w, setW] = useState(320);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const set = () => setW(Math.max(80, Math.round(el.getBoundingClientRect().width)));
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const H = 84, cy = 42, A = 26;
  const n = reactions.length || 1;
  const turns = n / 4; // four base pairs per half-turn
  const y = (x: number, s: number) => cy - s * A * Math.sin((Math.PI * turns * x) / w);
  const strand = (s: number) => {
    let p = '';
    for (let x = 0; x <= w; x += 2) p += (p ? ' L' : 'M') + x + ' ' + y(x, s).toFixed(1);
    return p + ' L' + w + ' ' + y(w, s).toFixed(1);
  };
  const cls: Record<Reaction, string> = { buy: 'ra', share: 'ri', ignore: 'rx' };
  return (
    <svg ref={ref} className="crowd" viewBox={`0 0 ${w} ${H}`} role="img" aria-label="One base pair per twin: amber would buy, violet would share, grey ignored">
      {reactions.map((r, i) => {
        const x = ((i + 0.5) * w) / n;
        return <line key={i} className={cls[r]} x1={x.toFixed(1)} x2={x.toFixed(1)} y1={y(x, 1).toFixed(1)} y2={y(x, -1).toFixed(1)} />;
      })}
      <path className="sv" d={strand(1)} style={{ strokeWidth: 1.6 }} />
      <path className="sa" d={strand(-1)} style={{ strokeWidth: 2 }} />
    </svg>
  );
}

/* ------------------------------------------------------------- validation */

function parseRun(text: string): RunData {
  const o = JSON.parse(text) as RunData;
  const bad = (m: string) => {
    throw new Error(m);
  };
  if (!o || typeof o !== 'object') bad('Expected one run object.');
  if (typeof o.id !== 'string' || typeof o.product !== 'string' || typeof o.segment !== 'string') bad('id, product and segment must be strings.');
  if (!Number.isInteger(o.rounds) || o.rounds < 1 || o.rounds > 5) bad('rounds must be a whole number from 1 to 5.');
  if (!Array.isArray(o.ideas) || o.ideas.length < 1 || o.ideas.length > 8) bad('ideas must be a list of 1 to 8 ideas.');
  o.ideas.forEach((d, i) => {
    if (typeof d.name !== 'string') bad(`ideas[${i}].name must be a string.`);
    for (const k of ['crowd', 'fitness'] as const) if (typeof d[k] !== 'number' || d[k] < 0 || d[k] > 1) bad(`ideas[${i}].${k} must be 0–1.`);
    if (typeof d.jev !== 'number' || d.jev < 0 || d.jev > 10) bad(`ideas[${i}].jev must be 0–10.`);
    if (!Number.isInteger(d.last_gen) || d.last_gen < 0 || d.last_gen > o.rounds) bad(`ideas[${i}].last_gen must be 0–rounds.`);
    d.research ??= '';
    d.feasibility ??= '';
  });
  if (!Array.isArray(o.crowd)) bad('crowd must be a list of twins.');
  o.crowd.forEach((t, i) => {
    if (!['buy', 'share', 'ignore'].includes(t.reaction)) bad(`crowd[${i}].reaction must be buy, share or ignore.`);
  });
  if (!Array.isArray(o.ad_rounds)) bad('ad_rounds must be a list.');
  if (!o.winner || typeof o.winner.headline !== 'string') bad('winner.headline is missing.');
  return o;
}

/* ------------------------------------------------------------------ page */

const SAMPLE_JSON = JSON.stringify(SAMPLE_RUN, null, 2);

export default function Landing() {
  const navigate = useNavigate();
  const [run, setRun] = useState<RunData>(SAMPLE_RUN);
  const [tab, setTab] = useState<Tab>('lineage');
  const [picked, setPicked] = useState<number | null>(null);
  const [json, setJson] = useState(SAMPLE_JSON);
  const [jerr, setJerr] = useState('');
  const [msg, setMsg] = useState('');
  const [ferr, setFerr] = useState('');
  const [replay, setReplay] = useState<{ tick: number } | null>(null);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const survivor = survivorIndex(run);
  const shown = picked ?? survivor;
  const win = run.ideas[survivor];
  const counts = useMemo(() => {
    const c = { buy: 0, share: 0, ignore: 0 };
    run.crowd.forEach((t) => c[t.reaction]++);
    return c;
  }, [run]);
  const totalAds = run.ad_rounds.reduce((a, r) => a + r.ads.length, 0);

  /* live-run replay: one tick per pipeline step, five steps per generation */
  const STEPS = 5;
  const totalTicks = run.rounds * STEPS;
  useEffect(() => {
    if (!replay) return;
    if (replay.tick >= totalTicks) {
      setReplay(null);
      return;
    }
    const id = window.setTimeout(() => setReplay({ tick: replay.tick + 1 }), reduceMotion() ? 60 : 650);
    return () => window.clearTimeout(id);
  }, [replay, totalTicks]);
  const tick = replay ? replay.tick : totalTicks;
  const curGen = Math.min(run.rounds, Math.floor(tick / STEPS) + 1);
  const curStep = replay ? tick % STEPS : STEPS;

  const open = useCallback((t: Tab, scroll = false) => {
    setTab(t);
    if (scroll) scrollToId('product');
  }, []);

  const anchor = (id: string) => (e: ReactMouseEvent) => {
    e.preventDefault();
    scrollToId(id);
  };
  const toNew = (e: ReactMouseEvent) => {
    e.preventDefault();
    navigate('/new');
  };

  const onTabKey = (e: ReactKeyboardEvent) => {
    const i = TABS.findIndex((t) => t.id === tab);
    let j = -1;
    if (e.key === 'ArrowRight') j = (i + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') j = (i - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') j = 0;
    else if (e.key === 'End') j = TABS.length - 1;
    if (j < 0) return;
    e.preventDefault();
    setTab(TABS[j].id);
    tabRefs.current[TABS[j].id]?.focus();
  };

  const onBrief = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = e.currentTarget.elements;
    const ideas = (f.namedItem('f-ideas') as HTMLTextAreaElement).value.split('\n').map((s) => s.trim()).filter(Boolean);
    const rounds = Number((f.namedItem('f-rounds') as HTMLInputElement).value);
    const twins = Number((f.namedItem('f-twins') as HTMLInputElement).value);
    const product = (f.namedItem('f-brief') as HTMLInputElement).value.trim();
    if (!ideas.length) return setFerr('Add at least one idea, one per line.');
    if (ideas.length > 8) return setFerr('Up to 8 ideas per run.');
    if (!product) return setFerr('Name the product.');
    if (!Number.isInteger(rounds) || rounds < 1 || rounds > 5) return setFerr('Selection rounds must be from 1 to 5.');
    if (!Number.isInteger(twins) || twins < 5 || twins > 50) return setFerr('Twins in the crowd must be from 5 to 50.');
    setFerr('');
    setRun(SAMPLE_RUN);
    setPicked(null);
    setReplay({ tick: 0 });
    setTab('live');
  };

  const loadJson = () => {
    try {
      const r = parseRun(json);
      setRun(r);
      setPicked(null);
      setReplay(null);
      setJerr('');
      setTab('lineage');
    } catch (err) {
      setJerr(err instanceof Error ? err.message : 'Could not read that JSON.');
    }
  };
  const resetJson = () => {
    setRun(SAMPLE_RUN);
    setJson(SAMPLE_JSON);
    setPicked(null);
    setReplay(null);
    setJerr('');
  };

  const fate = (i: number) => {
    const d = run.ideas[i];
    if (i === survivor) return 'Survived every round';
    if (d.last_gen === 0) return 'Selected out in round 1';
    return `Advanced ${d.last_gen === 1 ? 'a generation' : `${word(d.last_gen).toLowerCase()} generations`}, selected out in round ${d.last_gen + 1}`;
  };

  const titles: Record<Tab, string> = {
    brief: 'Brief the crowd.',
    live: replay ? `Generation ${curGen} of ${run.rounds} is running.` : 'Run complete. One idea is left.',
    lineage: `${word(run.ideas.length)} ideas went in. One carried on the line.`,
    crowd: `${word(run.crowd.length)} twins, one reaction each.`,
    ads: `${word(totalAds)} ads bred over ${word(run.ad_rounds.length).toLowerCase()} rounds.`,
    home: 'Take the survivor home.',
  };
  const runline = tab === 'brief' ? 'New run · draft' : `${run.id} · ${run.product} · ${run.segment}`;
  const runNum = run.id.replace(/^run_/, '');
  const url = tab === 'brief' ? 'darwin.studio/runs/new' : `darwin.studio/runs/${runNum}/${TABS.find((t) => t.id === tab)!.path}`;

  const pipe = [
    { b: 'Research', span: `Context for ${run.ideas.length} ideas written to TuringDB`, time: '0:42' },
    { b: 'Feasibility', span: "Jev's verdicts written to TuringDB", time: '0:18' },
    { b: 'Crowd', span: `${run.crowd.length} twins reacted`, time: '1:05' },
    { b: 'Ads', span: `${totalAds} ads bred by fal and PolyAI`, time: '2:10' },
    { b: 'Selection', span: 'Jev scored the ads with the ensemble', time: '0:31' },
  ];
  const genhint = replay
    ? `${pipe[curStep].b}: ${pipe[curStep].span.charAt(0).toLowerCase() + pipe[curStep].span.slice(1)}.`
    : 'One idea is left. The whole run, every reaction and score included, is written back to TuringDB.';

  const reactionLabel: Record<Reaction, string> = { buy: 'would buy', share: 'would share', ignore: 'ignored' };
  const winAd = run.ad_rounds.flatMap((r) => r.ads).find((a) => a.id === run.winner.ad_id);

  return (
    <div className="ds landing">
      <header className="wrap nav">
        <a className="brand" href="#top" onClick={anchor('top')}>
          <Finch />
          <span>Darwin Studio</span>
        </a>
        <nav aria-label="Main">
          <a href="#how" onClick={anchor('how')}>How it works</a>
          <a href="#trust" onClick={anchor('trust')}>Why trust it</a>
          <a href="#product" onClick={anchor('product')}>Product</a>
          <a href="#buy" onClick={anchor('buy')}>What you get</a>
        </nav>
      </header>

      <section id="top" className="wrap hero">
        <div>
          <h1>Let your ideas evolve before you launch them.</h1>
          <p>Darwin Studio drops your product ideas into a crowd of digital twins drawn from a live demographic graph. Ads are bred and scored, round after round, until one survives. You get the winning ad, and the data on who it worked for.</p>
          <div className="for"><i></i>For marketing teams testing a product or service before launch.</div>
          <div className="acts">
            <a className="btn p" href="/new" onClick={toNew}>Start a run</a>
            <a className="btn" href="#how" onClick={anchor('how')}>How it works</a>
          </div>
        </div>
        <figure className="perch">
          <svg className="mk" width="520" height="120" viewBox="0 60 520 120" role="img" aria-label="Darwin Studio logo: four finches with different beaks, the survivor in colour">
            <ellipse className="fg" cx="106" cy="146" rx="34" ry="26" /><circle className="fg" cx="90" cy="110" r="30" /><polygon className="fg" points="62,106 28,116 63,118" /><circle className="fk" cx="80" cy="104" r="4.5" />
            <ellipse className="fg" cx="226" cy="146" rx="34" ry="26" /><circle className="fg" cx="210" cy="110" r="30" /><polygon className="fg" points="182,108 132,124 184,118" /><circle className="fk" cx="200" cy="104" r="4.5" />
            <ellipse className="fv" cx="346" cy="146" rx="34" ry="26" /><circle className="fv" cx="330" cy="110" r="30" /><polygon className="fa" points="304,100 276,114 306,124" /><circle className="fe" cx="320" cy="104" r="4.5" />
            <ellipse className="fg" cx="466" cy="146" rx="34" ry="26" /><circle className="fg" cx="450" cy="110" r="30" /><polygon className="fg" points="422,106 408,114 423,120" /><circle className="fk" cx="440" cy="104" r="4.5" />
          </svg>
          <svg className="hb" viewBox="0 0 1200 60" preserveAspectRatio="none" aria-hidden="true" dangerouslySetInnerHTML={{ __html: HERO_HELIX }} />
          <figcaption>Like Darwin's finches, each beak is a different idea for the same brief. One survives, wearing the colours of the strand it came from.</figcaption>
        </figure>
      </section>

      <section id="how" className="sec">
        <div className="wrap">
          <h2>Five steps, run as a loop.</h2>
          <p className="lede">Ads and selection repeat until one ad is left. Then the whole run, every reaction and score included, is written back to TuringDB, so each run leaves a record of what worked, for whom and in what context.</p>
          <svg className="tb" viewBox="0 0 1200 36" preserveAspectRatio="none" aria-hidden="true" dangerouslySetInnerHTML={{ __html: STEPS_HELIX }} />
          <ol className="steps">
            <li><span className="dot"></span><h3>Research</h3><p>An agent and its research subagent dig into the idea and write the context into TuringDB.</p></li>
            <li><span className="dot"></span><h3>Feasibility</h3><p>Jev checks whether each idea is good and can actually be built. The verdict goes to TuringDB too.</p></li>
            <li><span className="dot"></span><h3>Crowd</h3><p>20 digital twins per market, synthesised from the research and stored as TuringDB nodes, scroll a feed and react. Simulated, and labelled so.</p></li>
            <li><span className="dot"></span><h3>Ads</h3><p>fal and PolyAI breed several ads per idea, written from what TuringDB knows about the audience.</p></li>
            <li><span className="dot"></span><h3>Selection</h3><p>Jev scores the ads with the ensemble. Weak ones are cut and survivors are bred again, until one is left.</p></li>
          </ol>
        </div>
      </section>

      <section id="trust" className="sec">
        <div className="wrap">
          <h2>Why the survivor is worth trusting.</h2>
          <div className="trust">
            <div><h3>Twins from real graph nodes</h3><p>The crowd isn't generic personas. Each twin is a real node in the TuringDB graph, with that person's interests and connections.</p></div>
            <div><h3>A judge that didn't write the ads</h3><p>fal and PolyAI make the ads; Jev scores them. The model that breeds an ad never grades its own work.</p></div>
            <div><h3>Memory across runs</h3><p>Every run is stored with its context and audience, so the ensemble can weigh in what worked before for the same group.</p><span className="tag">Next: past runs weigh in. Today: equal weights.</span></div>
          </div>
        </div>
      </section>

      <section id="product" className="sec prod">
        <div className="wrap">
          <div className="head"><h2>Inside the product</h2><span className="note">Sample run with made-up data, for illustration.</span></div>
          <div className="frame">
            <div className="bar"><i></i><i></i><i></i><span>{url}</span></div>
            <div className="app">
              <div className="apphead">
                <span className="brand"><Finch /><span>Darwin Studio</span></span>
                <div className="tabs" role="tablist" aria-label="App screens" onKeyDown={onTabKey}>
                  {TABS.map((t) => (
                    <button
                      key={t.id}
                      ref={(el) => { tabRefs.current[t.id] = el; }}
                      type="button"
                      role="tab"
                      id={`t-${t.id}`}
                      aria-controls={`s-${t.id}`}
                      aria-selected={tab === t.id}
                      tabIndex={tab === t.id ? 0 : -1}
                      onClick={() => setTab(t.id)}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
              </div>
              <div><div className="run">{runline}</div><h3>{titles[tab]}</h3></div>

              {/* New brief */}
              <div className="screen" id="s-brief" role="tabpanel" aria-labelledby="t-brief" hidden={tab !== 'brief'}>
                <form className="brief" noValidate onSubmit={onBrief}>
                  <label className="full" htmlFor="f-ideas">Ideas to test <small>One per line. Up to 8.</small>
                    <textarea id="f-ideas" name="f-ideas" defaultValue={SAMPLE_RUN.ideas.map((d) => d.name).join('\n')} />
                  </label>
                  <label htmlFor="f-brief">Product <input id="f-brief" name="f-brief" defaultValue="Oat-based energy drink" /></label>
                  <label htmlFor="f-seg">Audience segment <small>From the TuringDB graph</small>
                    <select id="f-seg" name="f-seg" defaultValue="uk_students_18_24">
                      <option value="uk_students_18_24">UK students 18–24</option>
                      <option value="uk_young_pros_25_34">UK young professionals 25–34</option>
                      <option value="uk_gym_regulars">UK gym regulars</option>
                    </select>
                  </label>
                  <label htmlFor="f-rounds">Selection rounds <input id="f-rounds" name="f-rounds" type="number" min={1} max={5} defaultValue={3} inputMode="numeric" /></label>
                  <label htmlFor="f-twins">Twins in the crowd <input id="f-twins" name="f-twins" type="number" min={5} max={50} defaultValue={20} inputMode="numeric" /></label>
                  <div className="full"><div className="err" role="alert">{ferr}</div><button className="btn p" type="submit">Start run</button> <span className="note">In this preview, starting replays the sample run.</span></div>
                </form>
              </div>

              {/* Live run */}
              <div className="screen" id="s-live" role="tabpanel" aria-labelledby="t-live" hidden={tab !== 'live'}>
                <div className="panels">
                  <div className="panel">
                    <h4>Generation {curGen} of {run.rounds}</h4>
                    <div className="meter" aria-hidden="true"><i style={{ width: `${(tick / totalTicks) * 100}%` }}></i></div>
                    <p>{genhint}</p>
                  </div>
                </div>
                <ol className="pipe">
                  {pipe.map((s, k) => {
                    const done = !replay || k < curStep;
                    const on = !!replay && k === curStep;
                    return (
                      <li key={s.b} className={on ? 'on' : done ? 'done' : undefined}>
                        <i className="st" aria-hidden="true"></i>
                        <div><b>{s.b}</b> <span>{s.span}</span></div>
                        <time>{done ? s.time : on ? 'running' : ''}</time>
                      </li>
                    );
                  })}
                </ol>
                <div>
                  {replay ? (
                    <span className="note">Replaying the sample run…</span>
                  ) : (
                    <div className="row" style={{ maxWidth: 480 }}>
                      <button type="button" className="btn p" onClick={() => open('lineage')}>See the lineage</button>
                      <button type="button" className="btn" onClick={() => open('ads')}>See the ad rounds</button>
                    </div>
                  )}
                </div>
              </div>

              {/* Lineage */}
              <div className="screen" id="s-lineage" role="tabpanel" aria-labelledby="t-lineage" hidden={tab !== 'lineage'}>
                <Lineage run={run} selected={picked} onSelect={(i) => setPicked(i)} />
                <div className="legend">
                  <span><i style={{ background: 'var(--amber)' }}></i>Surviving lineage</span>
                  <span><i style={{ background: 'var(--violet)' }}></i>Second strand</span>
                  <span><i style={{ background: 'var(--ink)' }}></i>Advanced a generation</span>
                  <span><i style={{ background: 'var(--grey)' }}></i>Selected out</span>
                  <span>Select an idea to see its details.</span>
                </div>
                <div className="side" aria-live="polite">
                  <h4>{run.ideas[shown].name}</h4>
                  <p><b>Research</b>{run.ideas[shown].research}</p>
                  <p><b>Jev on feasibility</b>{run.ideas[shown].feasibility}</p>
                  <p><b>Scores</b>Crowd {sc(run.ideas[shown].crowd)} · Jev {run.ideas[shown].jev.toFixed(1)} · fitness {sc(run.ideas[shown].fitness)}</p>
                  <p><b>Fate</b>{fate(shown)}</p>
                </div>
                <div className="panels">
                  <div className="panel">
                    <h4>The crowd</h4>
                    <p>{run.crowd.length} people sampled from TuringDB, one base pair each, reacting to the survivor.</p>
                    <div><CrowdHelix reactions={run.crowd.map((t) => t.reaction)} /></div>
                    <div className="legend">
                      <span><i style={{ background: 'var(--amber)' }}></i>{counts.buy} would buy</span>
                      <span><i style={{ background: 'var(--violet)' }}></i>{counts.share} would share</span>
                      <span><i style={{ background: 'var(--grey)' }}></i>{counts.ignore} ignored</span>
                    </div>
                  </div>
                  <div className="panel">
                    <h4>Jev's verdict</h4>
                    <p style={{ font: 'italic 19px/1.4 Newsreader,serif', color: 'var(--ink)' }}>"{run.winner.verdict}"</p>
                    <div className="nums">
                      <span><b>{win.jev.toFixed(1)}</b>Jev score</span>
                      <span><b>{sc(win.crowd)}</b>crowd score</span>
                      <span><b>{sc(win.fitness)}</b>fitness</span>
                    </div>
                  </div>
                  <div className="panel">
                    <h4>The winning ad</h4>
                    <div className="ad"><b>{run.winner.headline}</b><span>Ad {run.winner.ad_id} · {run.winner.media}</span></div>
                    <div className="row"><button type="button" className="btn p" style={{ flex: "none" }} onClick={() => open("ads")}>Open the ad</button></div>
                  </div>
                </div>
              </div>

              {/* Crowd */}
              <div className="screen" id="s-crowd" role="tabpanel" aria-labelledby="t-crowd" hidden={tab !== 'crowd'}>
                <div className="legend">
                  <span><i style={{ background: 'var(--amber)' }}></i>{counts.buy} would buy</span>
                  <span><i style={{ background: 'var(--violet)' }}></i>{counts.share} would share</span>
                  <span><i style={{ background: 'var(--grey)' }}></i>{counts.ignore} ignored</span>
                  <span>Reacting to “{run.winner.headline}”</span>
                </div>
                <div className="twins">
                  {run.crowd.map((t) => (
                    <div className="twin" key={t.id}>
                      <b>{t.name}, {t.age}</b>
                      <code>{t.node} · {t.city}</code>
                      <p>{t.quote}</p>
                      <span className={`pill ${t.reaction}`}>{reactionLabel[t.reaction]}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Ads */}
              <div className="screen" id="s-ads" role="tabpanel" aria-labelledby="t-ads" hidden={tab !== 'ads'}>
                <div className="rounds">
                  {run.ad_rounds.map((r) => (
                    <div key={r.name}>
                      <h4>{r.name}</h4>
                      {r.ads.map((a) => (
                        <div key={a.id} className={'var' + (a.fate === 'kept' ? '' : ' ' + a.fate)}>
                          <small>Ad {a.id} · {a.idea} · crowd {sc(a.crowd)}</small>
                          <b>{a.headline}</b>
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </div>

              {/* Take it home */}
              <div className="screen" id="s-home" role="tabpanel" aria-labelledby="t-home" hidden={tab !== 'home'}>
                <div className="panels">
                  <div className="panel">
                    <h4>The winning ad</h4>
                    <div className="ad"><b>{run.winner.headline}</b><span>Ad {run.winner.ad_id} · {run.winner.media}</span></div>
                    <p>{winAd ? `${winAd.idea}, crowd ${sc(winAd.crowd)}.` : ''} fal visual, PolyAI voice spot, and Jev's verdict and scores.</p>
                    <div className="row"><button type="button" className="btn p" onClick={() => setMsg('Preview only: in the app this gets you the ad files.')}>Get the ad</button></div>
                  </div>
                  <div className="panel">
                    <h4>The data behind it</h4>
                    <p>{run.segment}: {run.crowd.length} twins, every reaction, and the graph connections behind them, from the live TuringDB graph.</p>
                    <div className="nums">
                      <span><b>{counts.buy}</b>would buy</span>
                      <span><b>{counts.share}</b>would share</span>
                      <span><b>{counts.ignore}</b>ignored</span>
                    </div>
                  </div>
                </div>
                <div className="err" role="status" style={{ color: 'var(--violet)' }}>{msg}</div>
              </div>
            </div>
          </div>

          <details className="own">
            <summary>For the backend: load your own run JSON</summary>
            <p>The preview renders entirely from one run object in this shape. Paste output from the backend to see it here. Scores are 0–1 for crowd and fitness, 0–10 for Jev; reaction is buy, share or ignore.</p>
            <textarea spellCheck={false} aria-label="Run JSON" value={json} onChange={(e) => setJson(e.target.value)} />
            <div className="row" style={{ maxWidth: 480 }}>
              <button type="button" className="btn p" onClick={loadJson}>Render this run</button>
              <button type="button" className="btn" onClick={resetJson}>Back to the sample</button>
            </div>
            <div className="err" role="alert">{jerr}</div>
          </details>
        </div>
      </section>

      <section id="buy" className="sec">
        <div className="wrap">
          <h2>What a marketing team takes home.</h2>
          <div className="offers">
            <div className="offer a">
              <h3>The winning ad</h3>
              <p>The idea that survived every round, with the ad that won it.</p>
              <ul><li>fal visual, ready to run</li><li>PolyAI voice spot</li><li>Jev's verdict and scores</li></ul>
              <a className="btn" href="#product" onClick={(e) => { e.preventDefault(); open('ads', true); }}>See the ad rounds</a>
            </div>
            <div className="offer">
              <h3>The data behind it</h3>
              <p>Who it worked on, who it didn't, and why, from the live TuringDB graph.</p>
              <ul><li>Segment profile and connections</li><li>Reaction log from every twin</li><li>What worked for this audience in past runs</li></ul>
              <a className="btn" href="#product" onClick={(e) => { e.preventDefault(); open('crowd', true); }}>See the crowd</a>
            </div>
          </div>
        </div>
      </section>

      <footer>
        <div className="wrap">
          <span className="brand"><Finch size={26} /><span style={{ color: 'var(--ink)' }}>Darwin Studio</span></span>
          <span>A hackathon project · built on TuringDB, fal and PolyAI</span>
        </div>
      </footer>
    </div>
  );
}
