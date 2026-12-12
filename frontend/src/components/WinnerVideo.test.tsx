import { describe, expect, it } from 'vitest'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import fixture from '../dev/fixture.jsonl?raw'
import type { Event } from '../types'
import { reduceAll } from '../state/reducer'
import { RunContext, type RunCtx } from '../state/context'
import { WinnerScreen } from '../screens/WinnerScreen'
import { AdModal } from './AdModal'
import { adVideo, posterFor } from './WinnerVideo'

const base: Event[] = fixture.split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l))

function render(node: React.ReactNode, extra: Partial<Event>[] = [], mode: RunCtx['mode'] = 'live') {
  let seq = base[base.length - 1].seq
  const evs = [...base, ...extra.map((e) => ({ ts: 0, run_id: base[0].run_id, ...e, seq: ++seq }) as Event)]
  const state = reduceAll(evs)
  const ctx: RunCtx = {
    runId: state.id, mode, readOnly: true, speed: 5, state, basePath: '/dev',
    selectedAdId: null, selectAd: () => {}, openAd: () => {}, navigateToRun: () => {},
  }
  return {
    state,
    html: renderToString(
      <MemoryRouter>
        <RunContext.Provider value={ctx}>{node}</RunContext.Provider>
      </MemoryRouter>,
    ),
  }
}

function winnerId(): string {
  const st = reduceAll(base)
  const id = st.winnerId ?? st.finals.finalist_ids[0] ?? Object.keys(st.ads)[0]
  return id
}

describe('winner 20 s video', () => {
  it('poster and video helpers', () => {
    const a = { kind: 'video' as const, url: '/runs/r/assets/ad_x_ad20.mp4', model: 'fal: x + ffmpeg', prompt: '', cost_usd: 1.2 }
    expect(posterFor(a)).toBe('/runs/r/assets/ad_x_ad20.jpg')
    expect(adVideo(undefined)).toBeUndefined()
  })

  it('shows render progress from log events, then the video with the honesty label', () => {
    const id = winnerId()
    const finish: Partial<Event> = { type: 'run_finished', data: { winner_id: id, stats: {} } }
    const progress: Partial<Event> = {
      type: 'log',
      data: { level: 'info', message: 'Winner video: shot 2/3 animated', winner_video: { step: 'animate', done: 5, total: 10 } },
    }
    const busy = render(<WinnerScreen />, [finish, progress]).html
    expect(busy).toContain('Rendering with fal')
    expect(busy).toContain('shot 2/3 animated')

    const asset = { kind: 'video', url: `/runs/r/assets/${id}_ad20.mp4`, model: 'fal: hailuo + ffmpeg', prompt: '', cost_usd: 1.19 }
    const done = render(<WinnerScreen />, [finish, progress, { type: 'asset_rendered', data: { ad_id: id, asset } }]).html
    expect(done).toContain('<video')
    expect(done).toContain(`${id}_ad20.jpg`)
    expect(done).toContain('AI-generated with fal · storyboard by Claude')
    const modal = render(<AdModal adId={id} onClose={() => {}} />, [finish, { type: 'asset_rendered', data: { ad_id: id, asset } }]).html
    expect(modal).toContain('<video')
  })

  it('offers the button only live (never in a replay)', () => {
    const id = winnerId()
    const finish: Partial<Event> = { type: 'run_finished', data: { winner_id: id, stats: {} } }
    expect(render(<WinnerScreen />, [finish]).html).toContain('Make the 20 s video ad')
    expect(render(<WinnerScreen />, [finish], 'replay').html).not.toContain('Make the 20 s video ad')
  })
})
