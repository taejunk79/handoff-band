// none: the service is known not to have this window (for example a plan with a weekly limit only)
export type Limit = { kind: string; percentUsed: number; resetsAt: string | null; none?: boolean }
export type Spend = { tokens: number; cost: number | null; limits?: Limit[] }
export type CliUsage = {
  claude: Spend | null
  codex: Spend | null
  gemini: Spend | null
  at: number
}
export type Phase = 'idle' | 'writing' | 'clearing'
export type Ctx = {
  percent: number | null
  tokens: number | null
  window: number
  // Token count at which auto-compaction runs; null when it is off or unknown
  compactAt?: number | null
  limits: Limit[]
  costUsd: number | null
}

declare module 'claude-code' {
  interface PluginState {
    'handoff-band': {
      usage: CliUsage | null
      phase: Phase
      isBusy: boolean
      ctx: Ctx | null
    }
  }
}
