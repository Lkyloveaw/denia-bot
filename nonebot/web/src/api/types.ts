export type SessionResponse = {
  csrf: string
  must_change?: boolean
}

export type MetaResponse = {
  version: string
  package_version: string
  build: { commit?: string; built_at?: string }
  features: {
    assistant?: boolean
    files?: boolean
    image_gen?: boolean
    tts?: boolean
  }
}

export type SectionState = {
  ok: boolean
  error?: string | null
}

export type OverviewLlm = {
  ok: number
  total: number
  fail: number
  p95_ms: number | null
  avg_ms: number | null
}

export type OverviewRate = {
  total_per_min: number
  recv_per_min: number | null
  sent_per_min: number | null
  window_seconds: number | null
  samples: number | null
}

export type OverviewResponse = {
  generated_at: number
  cache_ttl?: number
  bot: SectionState & {
    connected?: boolean | null
    pid?: number | null
    uptime?: number | null
    version?: string | null
    started_at?: number | null
  }
  today: SectionState & {
    messages?: number | null
    replies?: number | null
    tokens?: number | null
    tasks_pending?: number | null
    tasks_running?: number | null
    subscriptions_due?: number | null
    alerts?: number | null
  }
  recent: Array<{ at: number; kind: string; title: string; detail?: string; href?: string }>
  server: SectionState & {
    enabled?: boolean
    cpu?: number | null
    memory?: number | null
    disk?: number | null
    load?: string | null
    uptime?: number | null
    temp?: number | null
    llm?: OverviewLlm | null
    rate?: OverviewRate | null
  }
  errors: string[]
}

export type TimelineSource = 'bilibili' | 'game_event'

export type TimelineItem = {
  id: string
  source: TimelineSource
  kind: string
  raw_id: string
  account_id: string | number | null
  account_name: string | null
  account_url: string | null
  title: string | null
  excerpt: string | null
  url: string | null
  published_at: string | number | null
  starts_at: string | number | null
  ends_at: string | number | null
  sort_at: string | number | null
  sessions: string[]
  delivery_status: string | null
  official: boolean
  game_id: string | number | null
}

export type TimelineSourceError = { source: string; reason: string }

export type TimelineResponse = {
  items: TimelineItem[]
  next_cursor: string | null
  has_more: boolean
  generated_at: string | number | null
  errors: TimelineSourceError[]
}

export type BotNameResponse = { name: string; source: string }
export type TokenSummary = {
  totals: { today: number; week: number; month: number; all?: number }
  models: Array<{ model: string; tokens: number; calls: number; share: number }>
  daily: Array<{ day: string; tokens: number; calls: number }>
  range: { days: number; from?: string; to?: string }
}
