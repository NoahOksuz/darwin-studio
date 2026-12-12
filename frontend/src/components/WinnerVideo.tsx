import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { useRun } from '../state/context'
import type { Ad, Asset } from '../types'
import { fmtUsd } from '../theme'
import { useAction } from './useAction'

const PREFIX = 'Winner video:'

/** The ad's 20 s video (backend/render/video_ad.py writes <ad_id>_ad20.mp4 + a poster .jpg). */
export function adVideo(ad: Ad | undefined): Asset | undefined {
  if (!ad) return undefined
  const vids = ad.assets.filter((a) => a.kind === 'video')
  return [...vids].reverse().find((a) => a.url.endsWith('_ad20.mp4')) ?? vids[vids.length - 1]
}

export function posterFor(a: Asset): string | undefined {
  return a.url.endsWith('_ad20.mp4') ? a.url.replace(/\.mp4$/, '.jpg') : undefined
}

export function VideoPlayer({ asset, autoPlay = false, compact = false }: { asset: Asset; autoPlay?: boolean; compact?: boolean }) {
  const ref = useRef<HTMLVideoElement>(null)
  const [muted, setMuted] = useState(true)
  return (
    <div className={'ad-video' + (compact ? ' compact' : '')}>
      <video
        ref={ref}
        src={asset.url}
        poster={posterFor(asset)}
        autoPlay={autoPlay}
        muted={muted}
        loop={autoPlay}
        playsInline
        controls
        preload="metadata"
        onVolumeChange={(e) => setMuted(e.currentTarget.muted)}
      />
      {muted && (
        <button
          className="sm unmute"
          onClick={() => {
            const v = ref.current
            if (!v) return
            v.muted = false
            setMuted(false)
            if (v.paused) void v.play().catch(() => undefined)
          }}
        >
          🔊 Sound on
        </button>
      )}
    </div>
  )
}

export function HonestyLabel({ asset }: { asset: Asset }) {
  return (
    <div className="tiny faint ad-video-label">
      <span className="sim-tag">AI</span> AI-generated with fal · storyboard by Claude · {asset.model}
      {asset.cost_usd > 0 ? ` · ${fmtUsd(asset.cost_usd)}` : ''}
    </div>
  )
}

/** Winner screen block: the 20 s ad, its render progress, or a button to make it. */
export function WinnerVideo({ ad, provisional }: { ad: Ad; provisional: boolean }) {
  const { state, runId, mode } = useRun()
  const act = useAction()
  const video = adVideo(ad)
  const [requested, setRequested] = useState(false)
  const lines = state.logs.filter((l) => l.message.startsWith(PREFIX))
  const last = lines[lines.length - 1]
  const step = last?.winner_video?.step
  const rendering = !video && !!last && step !== 'failed' && step !== 'done'
  const failed = !video && step === 'failed'
  useEffect(() => {
    if (video) setRequested(false)
  }, [video])

  if (video)
    return (
      <section className="winner-video">
        <div className="row wrap" style={{ alignItems: 'baseline', gap: '0.8rem' }}>
          <h3>The 20-second ad</h3>
          <span className="tiny muted">built from the winning genome · 3 shots · voice-over · end card</span>
        </div>
        <VideoPlayer asset={video} autoPlay />
        <HonestyLabel asset={video} />
      </section>
    )

  if (rendering || requested) {
    const done = last?.winner_video?.done ?? 0
    const total = last?.winner_video?.total ?? 10
    return (
      <section className="winner-video">
        <h3>The 20-second ad</h3>
        <div className="ad-video rendering">
          <div className="col" style={{ gap: '0.6rem', alignItems: 'center' }}>
            <div className="caps muted">Rendering with fal…</div>
            <div className="vid-progress">
              <span style={{ width: `${Math.min(100, Math.round((100 * done) / total))}%` }} />
            </div>
            <div className="small">{last ? last.message.slice(PREFIX.length).trim() : 'starting…'}</div>
            <ul className="tiny faint vid-steps">
              {lines.slice(-5).map((l) => (
                <li key={l.seq} className={l.level === 'warn' ? 'warn' : undefined}>
                  {l.message.slice(PREFIX.length).trim()}
                </li>
              ))}
            </ul>
          </div>
        </div>
        <div className="tiny faint">AI-generated with fal · storyboard by Claude — takes 2–4 minutes</div>
      </section>
    )
  }

  if (mode !== 'live' || provisional) return null
  return (
    <section className="winner-video">
      <div className="row wrap" style={{ alignItems: 'center', gap: '0.8rem' }}>
        <h3>The 20-second ad</h3>
        <button
          className="primary sm"
          disabled={act.busy}
          onClick={() =>
            act.run(async () => {
              const go = async (confirm?: boolean) => {
                const r = await api.winnerVideo(runId, { ad_id: ad.id, confirm_over_budget: confirm, force: failed ? false : undefined })
                setRequested(!r.cached)
                return r
              }
              try {
                return await go()
              } catch (e) {
                const body = (e as { body?: { needs_confirmation?: boolean; estimated_usd?: number } }).body
                if (body?.needs_confirmation && window.confirm(`Estimated ${fmtUsd(body.estimated_usd ?? 0)} — over budget. Render anyway?`))
                  return await go(true)
                throw e
              }
            }, 'video requested')
          }
        >
          {failed ? 'Retry the 20 s video (fal)' : 'Make the 20 s video ad (fal, ≈ $1.20)'}
        </button>
        {failed && last && <span className="tiny" style={{ color: 'var(--bad)' }}>{last.message.slice(PREFIX.length).trim()}</span>}
        {act.error && <span className="tiny" style={{ color: 'var(--bad)' }}>{act.error}</span>}
      </div>
    </section>
  )
}
