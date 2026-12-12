import { useCallback, useState } from 'react'
import { errText } from '../api'

/** Wraps an async API call with busy / error / last-result state. */
export function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const run = useCallback(async <T,>(fn: () => Promise<T>, okMsg?: string): Promise<T | undefined> => {
    setBusy(true)
    setError(null)
    setMsg(null)
    try {
      const r = await fn()
      if (okMsg) setMsg(okMsg)
      return r
    } catch (e) {
      setError(errText(e))
      return undefined
    } finally {
      setBusy(false)
    }
  }, [])
  return { busy, error, msg, run, setError }
}
