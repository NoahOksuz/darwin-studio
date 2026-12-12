import { createContext, useContext } from 'react'
import type { StreamMode } from '../api'
import type { RunState } from './reducer'
import type { Brief } from '../types'

/** Edits the breeder makes to the derived brief at the research gate (sent with approveResearch). */
export type BriefDraft = Partial<Pick<Brief, 'product' | 'brand' | 'audience_notes' | 'brand_rules' | 'banned_claims'>>

export interface RunCtx {
  runId: string
  mode: StreamMode
  readOnly: boolean
  speed: number
  state: RunState
  basePath: string
  selectedAdId: string | null
  selectAd: (id: string | null) => void
  openAd: (id: string) => void
  navigateToRun: (id: string) => void
  briefDraft?: BriefDraft
  setBriefDraft?: (d: BriefDraft) => void
}

export const RunContext = createContext<RunCtx | null>(null)

export function useRun(): RunCtx {
  const c = useContext(RunContext)
  if (!c) throw new Error('useRun outside RunContext')
  return c
}
