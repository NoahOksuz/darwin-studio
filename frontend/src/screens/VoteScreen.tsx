import { useEffect, useState } from 'react'
import { ApiError, api, errText, voterId, type VoteCurrent } from '../api'

/** Mobile voting page: blind A/B/C finalists, one vote per phone per run. */
export function VoteScreen() {
  const [cur, setCur] = useState<VoteCurrent | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [voted, setVoted] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const poll = () =>
      api
        .voteCurrent()
        .then((c) => {
          if (!alive) return
          setCur(c)
          setErr(null)
          if (c.run_id) setVoted(localStorage.getItem(`darwin_voted_${c.run_id}`))
        })
        .catch((e) => alive && setErr(errText(e)))
    poll()
    const t = window.setInterval(poll, 2000)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [])

  const vote = async (label: string) => {
    if (!cur?.run_id || busy) return
    setBusy(true)
    try {
      await api.vote(label, voterId())
      localStorage.setItem(`darwin_voted_${cur.run_id}`, label)
      setVoted(label)
    } catch (e) {
      const body = e instanceof ApiError && e.body && typeof e.body === 'object' ? (e.body as Record<string, unknown>) : null
      if (body?.duplicate === true) {
        // a real duplicate: remember the vote the server has (not the label tapped now)
        const prev = typeof body.label === 'string' ? body.label : label
        localStorage.setItem(`darwin_voted_${cur.run_id}`, prev)
        setVoted(prev)
      } else if (e instanceof ApiError && e.status === 409) {
        // voting closed / no active vote: refresh instead of claiming the vote counted
        api.voteCurrent().then(setCur).catch(() => undefined)
        setErr(String(body?.error ?? 'voting is closed'))
      } else setErr(errText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="vote-page">
      <div style={{ textAlign: 'center', margin: '0.5rem 0 1rem' }}>
        <div className="serif" style={{ color: 'var(--gold)', fontSize: '1.8rem', fontWeight: 700 }}>
          Darwin Studio
        </div>
        <div className="muted serif" style={{ fontStyle: 'italic' }}>
          Which ad survives? You decide.
        </div>
      </div>
      {err && <div className="error" style={{ marginBottom: '1rem' }}>Can't reach the studio ({err}). Retrying…</div>}
      {!cur?.open || !cur.finalists?.length ? (
        <div className="empty">Voting isn't open yet. Keep this page open — it updates by itself.</div>
      ) : voted ? (
        <div className="reveal">
          <div className="big-label">{voted}</div>
          <h2 style={{ marginTop: '0.6rem' }}>Thank you!</h2>
          <p className="muted">Your vote is in. Watch the big screen to see if real people agree with the simulation.</p>
        </div>
      ) : (
        <>
          <div className="muted small" style={{ marginBottom: '0.8rem', textAlign: 'center' }}>
            Tap the ad you'd actually stop for. One vote per phone.
          </div>
          {cur.finalists.map((f) => (
            <div key={f.label} className="vote-card" onClick={() => vote(f.label)} role="button">
              <div className="row" style={{ alignItems: 'flex-start' }}>
                <span className="big-label">{f.label}</span>
                <div className="grow">
                  <div style={{ fontWeight: 700, fontSize: '1.15rem', lineHeight: 1.25 }}>{f.headline}</div>
                  <div className="muted" style={{ fontSize: '0.95rem', marginTop: '0.3rem' }}>
                    {f.script}
                  </div>
                </div>
              </div>
              {f.image_url && (
                <img src={f.image_url} alt="" style={{ width: '100%', borderRadius: 10, marginTop: '0.6rem' }} onError={(e) => ((e.target as HTMLImageElement).style.display = 'none')} />
              )}
              <button className="primary" style={{ width: '100%', marginTop: '0.7rem' }} disabled={busy}>
                Vote {f.label}
              </button>
            </div>
          ))}
        </>
      )}
    </div>
  )
}
