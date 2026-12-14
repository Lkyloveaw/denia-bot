<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, type Ref } from 'vue'
import { ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type GameInfo = {
  id: string
  name: string
  canonical_name: string
  source: string
}

type GameState = {
  status: string
  initial_count: number
  sent_count: number
}

type SubscriptionRow = {
  id: string
  revision: number
  bot_id: string
  kind: string
  target_id: string
  enabled: boolean
  games: string[]
  thresholds: number[] | null
  include_keywords: string[]
  exclude_keywords: string[]
  cover_mode: string | null
  access_allowed: boolean
  paused: boolean
  pause_reasons: string[]
  bot_online: boolean
  game_states: Record<string, GameState | null>
}

type UrgentRow = {
  bot_id: string
  user_id: string
  revision: number
  enabled: boolean
  games: string[]
  include_keywords: string[]
  exclude_keywords: string[]
  origin_session: string
  access_allowed: boolean
  paused: boolean
  pause_reasons: string[]
  bot_online: boolean
}

type SourceRow = {
  game_id: string
  source: string
  enabled: boolean
  cached: boolean
  checked_at: number | null
  fetched_at: number | null
  version: string
  stale: boolean
  complete: boolean
  valid_count: number
  expired_count: number
  invalid_count: number
  backoff_until: number | null
  error: string
  warning: string
  has_previous: boolean
  previous_fetched_at: number | null
}

type DeliveryRow = {
  id: number
  bot_id: string
  kind: string
  target_id: string
  game_id: string
  status: string
  detail: string
  at: number
}

type JobRow = {
  id: string
  status: string
  mode: string
  games: string[] | null
  bot_id: string
  created_at: number
  claimed_at: number | null
  finished_at: number | null
  result: unknown
  error: string
}

type RuntimeInfo = {
  bots: string[]
  at: number
  possibly_offline: boolean
}

type Overview = {
  settings: Record<string, unknown>
  runtime: RuntimeInfo
  games: GameInfo[]
  bot_ids: string[]
  subscriptions: SubscriptionRow[]
  urgent_targets: UrgentRow[]
  sources: SourceRow[]
  deliveries: DeliveryRow[]
  delivery_counts: Record<string, number>
  initializing_count: number
  jobs: JobRow[]
}

type PreviewTime = { label: string; at: number | null }

type PreviewEvent = {
  uid: string
  name: string
  start: number | null
  end: number | null
  description: string
  tags: string[]
  extra_times: PreviewTime[]
  cover: string
  url: string
}

type PreviewResult = {
  game_id: string
  events: PreviewEvent[]
  total: number
  omitted: number
  cached: boolean
  stale: boolean
  fetched_at: number | null
  checked_at: number | null
  error: string
  warning: string
  diagnostic: boolean
  access_allowed: boolean
}

type NumericKey =
  | 'poll_minutes'
  | 'lookahead_days'
  | 'max_new_per_cycle'
  | 'cover_max_total_mb'
  | 'cover_max_width'
  | 'urgent_trigger_days'
  | 'urgent_repeat_minutes'
  | 'urgent_daily_limit'
  | 'quiet_start'
  | 'quiet_end'

type SettingsForm = {
  enabled: boolean
  group_enabled: boolean
  private_enabled: boolean
  whitelist: string
  blacklist: string
  poll_minutes: string
  thresholds: string
  notify_new: boolean
  notify_on_subscribe: boolean
  lookahead_days: string
  max_new_per_cycle: string
  remind_only_active: boolean
  cover_mode: string
  include_description: boolean
  use_forward: boolean
  cover_max_total_mb: string
  cover_max_width: string
  source_sra: boolean
  source_akedata: boolean
  source_prts: boolean
  include_gacha: boolean
  urgent_enabled: boolean
  urgent_trigger_days: string
  urgent_repeat_minutes: string
  urgent_daily_limit: string
  quiet_start: string
  quiet_end: string
  aliases: Record<string, string>
}

type SubscriptionDraft = {
  id: string
  revision: number
  bot_id: string
  kind: string
  target_id: string
  enabled: boolean
  games: string[]
  thresholdMode: string
  thresholds: string
  cover_mode: string
  include_keywords: string
  exclude_keywords: string
}

type UrgentDraft = {
  bot_id: string
  user_id: string
  revision: number
  editing: boolean
  enabled: boolean
  games: string[]
  origin_session: string
  include_keywords: string
  exclude_keywords: string
}

const KIND_OPTIONS: ListboxOption[] = [
  { value: 'group', label: '群聊' },
  { value: 'private', label: '私聊' },
]
const THRESHOLD_MODE_OPTIONS: ListboxOption[] = [
  { value: 'inherit', label: '使用全局设置' },
  { value: 'custom', label: '自定义天数' },
  { value: 'off', label: '关闭到期提醒' },
]
const COVER_OPTIONS: ListboxOption[] = [
  { value: 'image', label: '图片' },
  { value: 'link', label: '封面链接' },
  { value: 'off', label: '关闭封面' },
]
const SUBSCRIPTION_COVER_OPTIONS: ListboxOption[] = [
  { value: '', label: '使用全局设置' },
  ...COVER_OPTIONS,
]
const JOB_STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
}
const DELIVERY_STATUS_LABELS: Record<string, string> = {
  success: '成功',
  failed: '失败',
  unknown: '结果未知',
  blocked: '策略拦截',
}

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const data = ref<Overview | null>(null)
const loading = ref(true)
const refreshing = ref(false)
const loaded = ref(false)
const loadError = ref('')
const conflictMessage = ref('')

const settingsRevision = ref<number | null>(null)
const settingsForm = reactive<SettingsForm>(createEmptySettingsForm())
const settingsErrors = ref<Record<string, string>>({})
const settingsDirty = ref(false)
const settingsSaving = ref(false)
const settingsNotice = ref('')
const settingsError = ref('')

const subForm = reactive<SubscriptionDraft>(emptySubscriptionDraft())
const subEditorOpen = ref(false)
const subSaving = ref(false)
const subError = ref('')
const subFieldErrors = ref<Record<string, string>>({})

const urgentForm = reactive<UrgentDraft>(emptyUrgentDraft())
const urgentEditorOpen = ref(false)
const urgentSaving = ref(false)
const urgentError = ref('')

const rowBusy = ref('')

const refreshGame = ref('')
const refreshBot = ref('')
const refreshNotice = ref('')
const refreshError = ref('')
const refreshBusy = ref(false)

const previewGame = ref('')
const previewSubscription = ref('')
const previewDiagnostic = ref(false)
const preview = ref<PreviewResult | null>(null)
const previewError = ref('')
const previewBusy = ref(false)

let jobTimer: number | null = null

const games = computed(() => data.value?.games ?? [])
const subscriptions = computed(() => data.value?.subscriptions ?? [])
const urgentTargets = computed(() => data.value?.urgent_targets ?? [])
const sources = computed(() => data.value?.sources ?? [])
const deliveries = computed(() => data.value?.deliveries ?? [])
const jobs = computed(() => data.value?.jobs ?? [])
const botIds = computed(() => data.value?.bot_ids ?? [])
const runtime = computed<RuntimeInfo>(
  () => data.value?.runtime ?? { bots: [], at: 0, possibly_offline: false },
)

const summaryText = computed(() => {
  const paused = subscriptions.value.filter((row) => row.paused).length
  return `${subscriptions.value.length} 个订阅 · 暂停 ${paused} 个 · 初始化中 ${data.value?.initializing_count ?? 0} 个游戏`
})
const runtimeText = computed(() => {
  const info = runtime.value
  if (!info.at) return '还没有机器人心跳记录。'
  const bots = info.bots.length ? info.bots.join('、') : '无在线账号'
  return `最近机器人心跳：${formatClock(info.at)} · ${
    info.possibly_offline ? '超过 10 分钟未更新，可能离线' : `记录账号：${bots}`
  }`
})
const botHint = computed(() =>
  botIds.value.length ? `已知账号：${botIds.value.join('、')}` : '尚无在线账号记录，请直接填写。',
)
const subTargetLabel = computed(() => (subForm.kind === 'group' ? '群号' : '对方 QQ 号'))
const previewGameOptions = computed<ListboxOption[]>(() =>
  games.value.map((game) => ({ value: game.id, label: game.name })),
)
const refreshGameOptions = computed<ListboxOption[]>(() => [
  { value: '', label: '默认：已使用的游戏' },
  ...games.value.map((game) => ({ value: game.id, label: game.name })),
])
const previewSubscriptionOptions = computed<ListboxOption[]>(() => [
  { value: '', label: '不应用会话过滤' },
  ...subscriptions.value.map((row) => ({
    value: row.id,
    label: `Bot ${row.bot_id} · ${row.kind === 'group' ? '群聊' : '私聊'} ${row.target_id}`,
  })),
])
const previewEvents = computed(() => preview.value?.events ?? [])
const deliveryCountsText = computed(() => {
  const counts: Record<string, number> = data.value?.delivery_counts ?? {}
  return `最近 ${deliveries.value.length} 条：成功 ${counts.success ?? 0} · 失败 ${counts.failed ?? 0} · 结果未知 ${counts.unknown ?? 0} · 已拦截 ${counts.blocked ?? 0}`
})
const previewStateText = computed(() => {
  const result = preview.value
  if (!result) return '尚未预览当前缓存。'
  if (!result.cached) {
    return result.diagnostic ? '没有可用的上次非空快照。' : '没有缓存，请先提交刷新数据任务。'
  }
  const parts = [
    result.diagnostic ? '上次非空快照（诊断，不代表当前活动）' : result.stale ? '旧缓存' : '缓存',
    `内容获取 ${formatClock(result.fetched_at)}`,
    `过滤后 ${result.total} 项${result.omitted ? `，另有 ${result.omitted} 项未展示` : ''}`,
  ]
  if (!result.access_allowed) parts.push('当前会话受访问策略限制')
  if (result.warning) parts.push(result.warning)
  if (result.error) parts.push(result.error)
  return parts.join(' · ')
})

onMounted(() => {
  void loadOverview({ fillSettings: true })
})

onBeforeUnmount(() => {
  if (jobTimer !== null) {
    window.clearTimeout(jobTimer)
    jobTimer = null
  }
})

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function recordOf(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {}
}

function textValue(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function numberValue(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function boolValue(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function numberList(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : []
}

function timeValue(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function createEmptySettingsForm(): SettingsForm {
  return {
    enabled: true,
    group_enabled: true,
    private_enabled: true,
    whitelist: '',
    blacklist: '',
    poll_minutes: '30',
    thresholds: '7, 3, 1',
    notify_new: true,
    notify_on_subscribe: true,
    lookahead_days: '45',
    max_new_per_cycle: '8',
    remind_only_active: true,
    cover_mode: 'image',
    include_description: false,
    use_forward: false,
    cover_max_total_mb: '5',
    cover_max_width: '720',
    source_sra: true,
    source_akedata: true,
    source_prts: true,
    include_gacha: true,
    urgent_enabled: false,
    urgent_trigger_days: '1',
    urgent_repeat_minutes: '120',
    urgent_daily_limit: '3',
    quiet_start: '23',
    quiet_end: '8',
    aliases: {},
  }
}

function emptySubscriptionDraft(): SubscriptionDraft {
  return {
    id: '',
    revision: 0,
    bot_id: '',
    kind: 'group',
    target_id: '',
    enabled: true,
    games: [],
    thresholdMode: 'inherit',
    thresholds: '',
    cover_mode: '',
    include_keywords: '',
    exclude_keywords: '',
  }
}

function emptyUrgentDraft(): UrgentDraft {
  return {
    bot_id: '',
    user_id: '',
    revision: 0,
    editing: false,
    enabled: true,
    games: [],
    origin_session: '',
    include_keywords: '',
    exclude_keywords: '',
  }
}

function parseGame(value: unknown): GameInfo | null {
  const row = recordOf(value)
  const id = textValue(row.id)
  if (!id) return null
  return {
    id,
    name: textValue(row.name, id),
    canonical_name: textValue(row.canonical_name, textValue(row.name, id)),
    source: textValue(row.source),
  }
}

function parseGameStates(value: unknown): Record<string, GameState | null> {
  const states: Record<string, GameState | null> = {}
  for (const [gameId, raw] of Object.entries(recordOf(value))) {
    if (!isRecord(raw)) {
      states[gameId] = null
      continue
    }
    states[gameId] = {
      status: textValue(raw.status, 'initializing'),
      initial_count: numberValue(raw.initial_count),
      sent_count: numberValue(raw.sent_count),
    }
  }
  return states
}

function parseSubscription(value: unknown): SubscriptionRow | null {
  const row = recordOf(value)
  const id = textValue(row.id)
  if (!id) return null
  const thresholds = Array.isArray(row.thresholds) ? numberList(row.thresholds) : null
  return {
    id,
    revision: numberValue(row.revision),
    bot_id: textValue(row.bot_id),
    kind: textValue(row.kind, 'group') === 'private' ? 'private' : 'group',
    target_id: textValue(row.target_id),
    enabled: boolValue(row.enabled, true),
    games: stringList(row.games),
    thresholds,
    include_keywords: stringList(row.include_keywords),
    exclude_keywords: stringList(row.exclude_keywords),
    cover_mode: textValue(row.cover_mode) || null,
    access_allowed: boolValue(row.access_allowed, true),
    paused: boolValue(row.paused, false),
    pause_reasons: stringList(row.pause_reasons),
    bot_online: boolValue(row.bot_online, false),
    game_states: parseGameStates(row.game_states),
  }
}

function parseUrgent(value: unknown): UrgentRow | null {
  const row = recordOf(value)
  const botId = textValue(row.bot_id)
  const userId = textValue(row.user_id)
  if (!botId || !userId) return null
  return {
    bot_id: botId,
    user_id: userId,
    revision: numberValue(row.revision),
    enabled: boolValue(row.enabled, true),
    games: stringList(row.games),
    include_keywords: stringList(row.include_keywords),
    exclude_keywords: stringList(row.exclude_keywords),
    origin_session: textValue(row.origin_session),
    access_allowed: boolValue(row.access_allowed, true),
    paused: boolValue(row.paused, false),
    pause_reasons: stringList(row.pause_reasons),
    bot_online: boolValue(row.bot_online, false),
  }
}

function parseSource(value: unknown): SourceRow | null {
  const row = recordOf(value)
  const gameId = textValue(row.game_id)
  if (!gameId) return null
  return {
    game_id: gameId,
    source: textValue(row.source),
    enabled: boolValue(row.enabled, true),
    cached: boolValue(row.cached, false),
    checked_at: timeValue(row.checked_at),
    fetched_at: timeValue(row.fetched_at),
    version: textValue(row.version),
    stale: boolValue(row.stale, false),
    complete: boolValue(row.complete, true),
    valid_count: numberValue(row.valid_count),
    expired_count: numberValue(row.expired_count),
    invalid_count: numberValue(row.invalid_count),
    backoff_until: timeValue(row.backoff_until),
    error: textValue(row.error),
    warning: textValue(row.warning),
    has_previous: boolValue(row.has_previous, false),
    previous_fetched_at: timeValue(row.previous_fetched_at),
  }
}

function parseDelivery(value: unknown): DeliveryRow | null {
  const row = recordOf(value)
  const id = numberValue(row.id)
  if (!id) return null
  return {
    id,
    bot_id: textValue(row.bot_id),
    kind: textValue(row.kind),
    target_id: textValue(row.target_id),
    game_id: textValue(row.game_id),
    status: textValue(row.status, 'unknown'),
    detail: textValue(row.detail),
    at: numberValue(row.at),
  }
}

function parseJob(value: unknown): JobRow | null {
  const row = recordOf(value)
  const id = textValue(row.id)
  if (!id) return null
  return {
    id,
    status: textValue(row.status, 'pending'),
    mode: textValue(row.mode, 'data'),
    games: Array.isArray(row.games) ? stringList(row.games) : null,
    bot_id: textValue(row.bot_id),
    created_at: numberValue(row.created_at),
    claimed_at: timeValue(row.claimed_at),
    finished_at: timeValue(row.finished_at),
    result: row.result ?? null,
    error: textValue(row.error),
  }
}

function parseTime(value: unknown): number | null {
  return timeValue(value)
}

function parsePreviewEvent(value: unknown): PreviewEvent | null {
  const row = recordOf(value)
  const name = textValue(row.name)
  if (!name) return null
  return {
    uid: textValue(row.uid),
    name,
    start: parseTime(row.start),
    end: parseTime(row.end),
    description: textValue(row.description),
    tags: stringList(row.tags),
    extra_times: Array.isArray(row.extra_times)
      ? row.extra_times
          .map((item) => recordOf(item))
          .map((item) => ({ label: textValue(item.label, '时间'), at: parseTime(item.at) }))
          .filter((item) => item.at !== null)
      : [],
    cover: textValue(row.cover),
    url: textValue(row.url),
  }
}

function parsePreview(value: unknown): PreviewResult {
  const row = recordOf(value)
  return {
    game_id: textValue(row.game_id),
    events: Array.isArray(row.events)
      ? row.events
          .map(parsePreviewEvent)
          .filter((item): item is PreviewEvent => item !== null)
      : [],
    total: numberValue(row.total),
    omitted: numberValue(row.omitted),
    cached: boolValue(row.cached, false),
    stale: boolValue(row.stale, false),
    fetched_at: parseTime(row.fetched_at),
    checked_at: parseTime(row.checked_at),
    error: textValue(row.error),
    warning: textValue(row.warning),
    diagnostic: boolValue(row.diagnostic, false),
    access_allowed: boolValue(row.access_allowed, true),
  }
}

function parseOverview(value: unknown): Overview {
  const row = recordOf(value)
  const runtimeRow = recordOf(row.runtime)
  return {
    settings: recordOf(row.settings),
    runtime: {
      bots: stringList(runtimeRow.bots),
      at: numberValue(runtimeRow.at),
      possibly_offline: boolValue(runtimeRow.possibly_offline, false),
    },
    games: Array.isArray(row.games)
      ? row.games.map(parseGame).filter((game): game is GameInfo => game !== null)
      : [],
    bot_ids: stringList(row.bot_ids),
    subscriptions: Array.isArray(row.subscriptions)
      ? row.subscriptions
          .map(parseSubscription)
          .filter((item): item is SubscriptionRow => item !== null)
      : [],
    urgent_targets: Array.isArray(row.urgent_targets)
      ? row.urgent_targets.map(parseUrgent).filter((item): item is UrgentRow => item !== null)
      : [],
    sources: Array.isArray(row.sources)
      ? row.sources.map(parseSource).filter((item): item is SourceRow => item !== null)
      : [],
    deliveries: Array.isArray(row.deliveries)
      ? row.deliveries
          .map(parseDelivery)
          .filter((item): item is DeliveryRow => item !== null)
      : [],
    delivery_counts: Object.fromEntries(
      Object.entries(recordOf(row.delivery_counts)).map(
        ([key, count]) => [key, numberValue(count)] as const,
      ),
    ),
    initializing_count: numberValue(row.initializing_count),
    jobs: Array.isArray(row.jobs)
      ? row.jobs.map(parseJob).filter((item): item is JobRow => item !== null)
      : [],
  }
}

function fillSettings(overview: Overview): void {
  const settings = overview.settings
  settingsRevision.value = numberValue(settings.revision)
  settingsForm.enabled = boolValue(settings.enabled, true)
  settingsForm.group_enabled = boolValue(settings.group_enabled, true)
  settingsForm.private_enabled = boolValue(settings.private_enabled, true)
  settingsForm.whitelist = stringList(settings.whitelist).join('\n')
  settingsForm.blacklist = stringList(settings.blacklist).join('\n')
  settingsForm.poll_minutes = String(numberValue(settings.poll_minutes, 30))
  settingsForm.thresholds = (Array.isArray(settings.thresholds)
    ? numberList(settings.thresholds)
    : [7, 3, 1]
  ).join(', ')
  settingsForm.notify_new = boolValue(settings.notify_new, true)
  settingsForm.notify_on_subscribe = boolValue(settings.notify_on_subscribe, true)
  settingsForm.lookahead_days = String(numberValue(settings.lookahead_days, 45))
  settingsForm.max_new_per_cycle = String(numberValue(settings.max_new_per_cycle, 8))
  settingsForm.remind_only_active = boolValue(settings.remind_only_active, true)
  settingsForm.cover_mode = textValue(settings.cover_mode) || 'image'
  settingsForm.include_description = boolValue(settings.include_description, false)
  settingsForm.use_forward = boolValue(settings.use_forward, false)
  settingsForm.cover_max_total_mb = String(numberValue(settings.cover_max_total_mb, 5))
  settingsForm.cover_max_width = String(numberValue(settings.cover_max_width, 720))
  settingsForm.source_sra = boolValue(settings.source_sra, true)
  settingsForm.source_akedata = boolValue(settings.source_akedata, true)
  settingsForm.source_prts = boolValue(settings.source_prts, true)
  settingsForm.include_gacha = boolValue(settings.include_gacha, true)
  settingsForm.urgent_enabled = boolValue(settings.urgent_enabled, false)
  settingsForm.urgent_trigger_days = String(numberValue(settings.urgent_trigger_days, 1))
  settingsForm.urgent_repeat_minutes = String(numberValue(settings.urgent_repeat_minutes, 120))
  settingsForm.urgent_daily_limit = String(numberValue(settings.urgent_daily_limit, 3))
  settingsForm.quiet_start = String(numberValue(settings.quiet_start, 23))
  settingsForm.quiet_end = String(numberValue(settings.quiet_end, 8))
  const aliases = recordOf(settings.aliases)
  settingsForm.aliases = Object.fromEntries(
    overview.games.map((game) => [game.id, textValue(aliases[game.id])] as const),
  )
  settingsDirty.value = false
  settingsErrors.value = {}
  settingsError.value = ''
  settingsNotice.value = `版本 ${settingsRevision.value}`
}

function applyOverview(overview: Overview, fill: boolean): void {
  data.value = overview
  if (fill || settingsRevision.value === null) fillSettings(overview)
  if (!previewGame.value || !overview.games.some((game) => game.id === previewGame.value)) {
    previewGame.value = overview.games[0]?.id ?? ''
  }
  if (refreshGame.value && !overview.games.some((game) => game.id === refreshGame.value)) {
    refreshGame.value = ''
  }
  if (
    previewSubscription.value &&
    !overview.subscriptions.some((row) => row.id === previewSubscription.value)
  ) {
    previewSubscription.value = ''
  }
  scheduleJobPoll(overview)
}

function scheduleJobPoll(overview: Overview): void {
  if (jobTimer !== null) {
    window.clearTimeout(jobTimer)
    jobTimer = null
  }
  if (overview.jobs.some((job) => job.status === 'pending' || job.status === 'running')) {
    jobTimer = window.setTimeout(() => {
      jobTimer = null
      void loadOverview()
    }, 5000)
  }
}

async function loadOverview(options: { fillSettings?: boolean } = {}): Promise<void> {
  refreshing.value = true
  loadError.value = ''
  try {
    const raw = await api.get<unknown>('/api/game-events')
    applyOverview(parseOverview(raw), options.fillSettings === true)
    loaded.value = true
  } catch (exc) {
    loadError.value = errorText(exc, '游戏活动数据加载失败')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

async function reloadAll(): Promise<void> {
  conflictMessage.value = ''
  subEditorOpen.value = false
  urgentEditorOpen.value = false
  Object.assign(subForm, emptySubscriptionDraft())
  Object.assign(urgentForm, emptyUrgentDraft())
  subError.value = ''
  urgentError.value = ''
  refreshError.value = ''
  subFieldErrors.value = {}
  await loadOverview({ fillSettings: true })
}

function handleMutationError(exc: unknown, fallback: string, target: Ref<string>): void {
  const message = errorText(exc, fallback)
  target.value = message
  if (exc instanceof ApiError && exc.status === 409) {
    conflictMessage.value = message
    toast.push('配置版本冲突，请重新加载后再操作', 'error')
  } else {
    toast.push(message, 'error')
  }
}

function formatClock(value: number | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value * 1000)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}

function gameName(id: string): string {
  return games.value.find((game) => game.id === id)?.name ?? id
}

function gameNames(ids: string[]): string {
  return ids.map(gameName).join('、') || '未选择游戏'
}

function kindLabel(kind: string): string {
  return kind === 'private' ? '私聊' : '群聊'
}

function botLabel(row: { bot_online: boolean }): string {
  if (runtime.value.possibly_offline) return '心跳较旧，可能离线'
  return row.bot_online ? '账号在线' : '账号未在线'
}

function subscriptionTarget(row: SubscriptionRow): string {
  return `${kindLabel(row.kind)} ${row.target_id}`
}

function gameStateText(row: SubscriptionRow): string {
  const entries = Object.entries(row.game_states)
  if (!entries.length) return '暂无游戏状态'
  return entries
    .map(([gameId, state]) => {
      const label =
        state?.status === 'ready' ? '已建立基线' : state?.status === 'initializing' ? '初始化中' : '待初始化'
      return `${gameName(gameId)}：${label}`
    })
    .join('；')
}

function sourceState(source: SourceRow): string {
  if (!source.enabled) return '源已关闭'
  if (!source.cached) return '暂无缓存'
  if (source.stale) return '使用旧缓存'
  if (!source.complete) return '结果不完整'
  return '正常'
}

function jobStatusLabel(status: string): string {
  return JOB_STATUS_LABELS[status] ?? status
}

function jobModeLabel(job: JobRow): string {
  return job.mode === 'check' ? '检查并推送' : '刷新数据'
}

function jobGamesLabel(job: JobRow): string {
  return job.games && job.games.length ? gameNames(job.games) : '已使用的游戏'
}

function deliveryStatusLabel(status: string): string {
  return DELIVERY_STATUS_LABELS[status] ?? status
}

function deliveryTone(status: string): string {
  if (status === 'success') return 'ok'
  if (status === 'blocked') return 'warn'
  return 'bad'
}

function jobResultText(job: JobRow): string {
  if (job.result === null || job.result === undefined) return ''
  try {
    const text = JSON.stringify(job.result)
    if (!text) return ''
    return text.length > 500 ? `${text.slice(0, 500)}…` : text
  } catch {
    return ''
  }
}

function httpUrl(value: string): string | null {
  return /^https?:\/\/[^\s]+$/i.test(value) ? value : null
}

function parseLines(value: string): string[] {
  return [...new Set(value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean))]
}

function parseThresholds(value: string): number[] {
  const tokens = value.trim().split(/[,，\s]+/).filter(Boolean)
  if (tokens.length > 10) throw new Error('提醒档位最多 10 个')
  if (tokens.some((token) => !/^\d+$/.test(token) || Number(token) < 1 || Number(token) > 365)) {
    throw new Error('提醒档位须为最多 10 个 1–365 天的整数')
  }
  return [...new Set(tokens.map(Number))].sort((a, b) => b - a)
}

function markSettingsDirty(key?: string): void {
  settingsDirty.value = true
  settingsNotice.value = '保存时会检查配置版本，避免覆盖机器人或其他管理员的修改。'
  if (key) delete settingsErrors.value[key]
}

function checkNumber(
  key: NumericKey,
  label: string,
  min: number,
  max: number,
  errors: Record<string, string>,
): void {
  const value: unknown = settingsForm[key]
  const raw = typeof value === 'number' ? String(value) : typeof value === 'string' ? value.trim() : ''
  if (!/^\d+$/.test(raw) || Number(raw) < min || Number(raw) > max) {
    errors[key] = `${label}须为 ${min}–${max} 的整数`
  }
}

async function saveSettings(): Promise<void> {
  const revision = settingsRevision.value
  if (revision === null) {
    settingsError.value = '请先重新加载全局设置。'
    return
  }
  const errors: Record<string, string> = {}
  checkNumber('poll_minutes', '轮询间隔', 15, 180, errors)
  checkNumber('lookahead_days', '展示未来天数', 0, 365, errors)
  checkNumber('max_new_per_cycle', '每轮新活动上限', 1, 100, errors)
  checkNumber('cover_max_total_mb', '每条图片预算', 1, 5, errors)
  checkNumber('cover_max_width', '封面最大宽度', 64, 720, errors)
  checkNumber('urgent_trigger_days', '紧急提醒触发天数', 1, 365, errors)
  checkNumber('urgent_repeat_minutes', '重复提醒间隔', 5, 1440, errors)
  checkNumber('urgent_daily_limit', '每天每人消息数', 1, 20, errors)
  checkNumber('quiet_start', '静默开始小时', 0, 23, errors)
  checkNumber('quiet_end', '静默结束小时', 0, 23, errors)
  let thresholds: number[] = []
  try {
    thresholds = parseThresholds(settingsForm.thresholds)
  } catch (exc) {
    errors.thresholds = errorText(exc, '提醒档位格式无效')
  }
  settingsErrors.value = errors
  if (Object.keys(errors).length) {
    settingsError.value = '请先修正标红的设置。'
    return
  }
  settingsSaving.value = true
  settingsError.value = ''
  try {
    const aliases = Object.fromEntries(
      Object.entries(settingsForm.aliases)
        .map(([id, name]) => [id, name.trim()] as const)
        .filter(([, name]) => name !== ''),
    )
    const patch = {
      enabled: settingsForm.enabled,
      group_enabled: settingsForm.group_enabled,
      private_enabled: settingsForm.private_enabled,
      whitelist: parseLines(settingsForm.whitelist),
      blacklist: parseLines(settingsForm.blacklist),
      poll_minutes: Number(settingsForm.poll_minutes),
      thresholds,
      notify_new: settingsForm.notify_new,
      notify_on_subscribe: settingsForm.notify_on_subscribe,
      lookahead_days: Number(settingsForm.lookahead_days),
      max_new_per_cycle: Number(settingsForm.max_new_per_cycle),
      remind_only_active: settingsForm.remind_only_active,
      cover_mode: settingsForm.cover_mode,
      include_description: settingsForm.include_description,
      use_forward: settingsForm.use_forward,
      cover_max_total_mb: Number(settingsForm.cover_max_total_mb),
      cover_max_width: Number(settingsForm.cover_max_width),
      source_sra: settingsForm.source_sra,
      source_akedata: settingsForm.source_akedata,
      source_prts: settingsForm.source_prts,
      include_gacha: settingsForm.include_gacha,
      urgent_enabled: settingsForm.urgent_enabled,
      urgent_trigger_days: Number(settingsForm.urgent_trigger_days),
      urgent_repeat_minutes: Number(settingsForm.urgent_repeat_minutes),
      urgent_daily_limit: Number(settingsForm.urgent_daily_limit),
      quiet_start: Number(settingsForm.quiet_start),
      quiet_end: Number(settingsForm.quiet_end),
      aliases,
    }
    const response = await api.post<{ settings?: unknown }>('/api/game-events/settings', {
      revision,
      settings: patch,
    })
    const saved = recordOf(response.settings)
    settingsRevision.value = numberValue(saved.revision, revision + 1)
    settingsDirty.value = false
    settingsNotice.value = `已保存，版本 ${settingsRevision.value}`
    toast.push('游戏活动全局设置已保存', 'success')
    await loadOverview({ fillSettings: true })
  } catch (exc) {
    handleMutationError(exc, '保存全局设置失败', settingsError)
  } finally {
    settingsSaving.value = false
  }
}

async function reloadSettings(): Promise<void> {
  if (settingsDirty.value) {
    const confirmed = await ask({
      title: '放弃未保存的设置？',
      message: '重新加载会丢弃当前未保存的全局设置改动。',
      confirmText: '重新加载',
      danger: true,
    })
    if (!confirmed) return
  }
  await loadOverview({ fillSettings: true })
  if (!loadError.value) toast.push('已重新加载全局设置', 'info')
}

function beginNewSubscription(): void {
  Object.assign(subForm, emptySubscriptionDraft())
  subError.value = ''
  subFieldErrors.value = {}
  subEditorOpen.value = true
}

function beginEditSubscription(row: SubscriptionRow): void {
  Object.assign(subForm, {
    id: row.id,
    revision: row.revision,
    bot_id: row.bot_id,
    kind: row.kind,
    target_id: row.target_id,
    enabled: row.enabled,
    games: [...row.games],
    thresholdMode: row.thresholds === null ? 'inherit' : row.thresholds.length ? 'custom' : 'off',
    thresholds: (row.thresholds ?? []).join(', '),
    cover_mode: row.cover_mode ?? '',
    include_keywords: row.include_keywords.join('\n'),
    exclude_keywords: row.exclude_keywords.join('\n'),
  })
  subError.value = ''
  subFieldErrors.value = {}
  subEditorOpen.value = true
}

function resetSubscriptionEditor(): void {
  beginNewSubscription()
}

async function saveSubscription(): Promise<void> {
  subError.value = ''
  subFieldErrors.value = {}
  const creating = !subForm.id
  if (creating) {
    if (!/^[1-9][0-9]{0,19}$/.test(subForm.bot_id.trim())) {
      subError.value = '机器人 QQ 号须为最多 20 位的正整数。'
      return
    }
    if (!/^[1-9][0-9]{0,19}$/.test(subForm.target_id.trim())) {
      subError.value = `${subTargetLabel.value}须为最多 20 位的正整数。`
      return
    }
    if (!subForm.games.length) {
      subError.value = '请至少选择一个游戏。'
      return
    }
  }
  let thresholds: number[] | null = null
  if (subForm.thresholdMode === 'off') thresholds = []
  if (subForm.thresholdMode === 'custom') {
    try {
      thresholds = parseThresholds(subForm.thresholds)
    } catch (exc) {
      subFieldErrors.value = { thresholds: errorText(exc, '提醒档位格式无效') }
      subError.value = '请先修正提醒档位。'
      return
    }
  }
  const payload: Record<string, unknown> = {
    bot_id: subForm.bot_id.trim(),
    kind: subForm.kind,
    target_id: subForm.target_id.trim(),
    enabled: subForm.enabled,
    games: [...subForm.games],
    thresholds,
    cover_mode: subForm.cover_mode || null,
    include_keywords: parseLines(subForm.include_keywords),
    exclude_keywords: parseLines(subForm.exclude_keywords),
  }
  if (subForm.id) {
    payload.id = subForm.id
    payload.revision = subForm.revision
  }
  subSaving.value = true
  try {
    const response = await api.post<{ subscription?: unknown }>(
      '/api/game-events/subscriptions',
      payload,
    )
    toast.push('游戏活动订阅已保存', 'success')
    await loadOverview()
    const saved = parseSubscription(response.subscription)
    if (saved) beginEditSubscription(saved)
    else if (subForm.id) {
      const row = subscriptions.value.find((item) => item.id === subForm.id)
      if (row) beginEditSubscription(row)
    }
  } catch (exc) {
    handleMutationError(exc, '保存订阅失败', subError)
  } finally {
    subSaving.value = false
  }
}

async function toggleSubscription(row: SubscriptionRow): Promise<void> {
  const key = `sub:${row.id}`
  if (rowBusy.value) return
  rowBusy.value = key
  try {
    await api.post('/api/game-events/subscriptions', {
      id: row.id,
      revision: row.revision,
      enabled: !row.enabled,
    })
    toast.push(row.enabled ? '订阅已暂停' : '订阅已启用', 'success')
    await loadOverview()
  } catch (exc) {
    handleMutationError(exc, '更新订阅失败', subError)
  } finally {
    rowBusy.value = ''
  }
}

async function deleteSubscription(row: SubscriptionRow): Promise<void> {
  const confirmed = await ask({
    title: '删除订阅？',
    message: `删除 ${kindLabel(row.kind)} ${row.target_id}（Bot ${row.bot_id}）的活动订阅？`,
    confirmText: '删除',
    danger: true,
  })
  if (!confirmed) return
  const key = `sub:${row.id}`
  if (rowBusy.value) return
  rowBusy.value = key
  try {
    await api.post(
      `/api/game-events/subscriptions/${encodeURIComponent(row.id)}/delete`,
      { revision: row.revision },
    )
    toast.push('订阅已删除', 'success')
    if (subForm.id === row.id) beginNewSubscription()
    await loadOverview()
  } catch (exc) {
    handleMutationError(exc, '删除订阅失败', subError)
  } finally {
    rowBusy.value = ''
  }
}

function beginNewUrgent(): void {
  Object.assign(urgentForm, emptyUrgentDraft())
  urgentError.value = ''
  urgentEditorOpen.value = true
}

function beginEditUrgent(row: UrgentRow): void {
  Object.assign(urgentForm, {
    bot_id: row.bot_id,
    user_id: row.user_id,
    revision: row.revision,
    editing: true,
    enabled: row.enabled,
    games: [...row.games],
    origin_session: row.origin_session,
    include_keywords: row.include_keywords.join('\n'),
    exclude_keywords: row.exclude_keywords.join('\n'),
  })
  urgentError.value = ''
  urgentEditorOpen.value = true
}

function resetUrgentEditor(): void {
  beginNewUrgent()
}

async function saveUrgent(): Promise<void> {
  urgentError.value = ''
  if (!/^[1-9][0-9]{0,19}$/.test(urgentForm.bot_id.trim())) {
    urgentError.value = '机器人 QQ 号须为最多 20 位的正整数。'
    return
  }
  if (!/^[1-9][0-9]{0,19}$/.test(urgentForm.user_id.trim())) {
    urgentError.value = '接收人 QQ 号须为最多 20 位的正整数。'
    return
  }
  if (!urgentForm.games.length) {
    urgentError.value = '请明确选择紧急提醒游戏。'
    return
  }
  const origin = urgentForm.origin_session.trim()
  if (origin && !/^(group|private):[1-9][0-9]{0,19}$/.test(origin)) {
    urgentError.value = '来源会话须为 group:号码 或 private:号码。'
    return
  }
  const payload: Record<string, unknown> = {
    bot_id: urgentForm.bot_id.trim(),
    user_id: urgentForm.user_id.trim(),
    enabled: urgentForm.enabled,
    games: [...urgentForm.games],
    origin_session: origin,
    include_keywords: parseLines(urgentForm.include_keywords),
    exclude_keywords: parseLines(urgentForm.exclude_keywords),
  }
  if (urgentForm.editing) payload.revision = urgentForm.revision
  urgentSaving.value = true
  try {
    const response = await api.post<{ target?: unknown }>('/api/game-events/urgent', payload)
    toast.push('紧急私聊目标已保存', 'success')
    await loadOverview()
    const saved = parseUrgent(response.target)
    if (saved) beginEditUrgent(saved)
  } catch (exc) {
    handleMutationError(exc, '保存紧急目标失败', urgentError)
  } finally {
    urgentSaving.value = false
  }
}

async function toggleUrgent(row: UrgentRow): Promise<void> {
  const key = `urgent:${row.bot_id}:${row.user_id}`
  if (rowBusy.value) return
  rowBusy.value = key
  try {
    await api.post('/api/game-events/urgent', {
      bot_id: row.bot_id,
      user_id: row.user_id,
      revision: row.revision,
      enabled: !row.enabled,
    })
    toast.push(row.enabled ? '紧急目标已暂停' : '紧急目标已启用', 'success')
    await loadOverview()
  } catch (exc) {
    handleMutationError(exc, '更新紧急目标失败', urgentError)
  } finally {
    rowBusy.value = ''
  }
}

async function deleteUrgent(row: UrgentRow): Promise<void> {
  const confirmed = await ask({
    title: '删除紧急目标？',
    message: `删除 QQ ${row.user_id}（Bot ${row.bot_id}）的紧急私聊提醒？`,
    confirmText: '删除',
    danger: true,
  })
  if (!confirmed) return
  const key = `urgent:${row.bot_id}:${row.user_id}`
  if (rowBusy.value) return
  rowBusy.value = key
  try {
    await api.post(
      `/api/game-events/urgent/${encodeURIComponent(row.bot_id)}/${encodeURIComponent(row.user_id)}/delete`,
      { revision: row.revision },
    )
    toast.push('紧急目标已删除', 'success')
    if (urgentForm.editing && urgentForm.bot_id === row.bot_id && urgentForm.user_id === row.user_id) {
      beginNewUrgent()
    }
    await loadOverview()
  } catch (exc) {
    handleMutationError(exc, '删除紧急目标失败', urgentError)
  } finally {
    rowBusy.value = ''
  }
}

async function queueRefresh(mode: 'data' | 'check'): Promise<void> {
  refreshError.value = ''
  refreshNotice.value = ''
  const bot = refreshBot.value.trim()
  if (mode === 'check' && !bot) {
    refreshError.value = '检查推送前请明确填写执行机器人账号。'
    return
  }
  refreshBusy.value = true
  try {
    const result = await api.post<{ job?: unknown }>('/api/game-events/refresh', {
      mode,
      bot_id: bot,
      games: refreshGame.value ? [refreshGame.value] : null,
    })
    const job = parseJob(result.job)
    if (job) {
      refreshNotice.value = `任务 ${job.id}（${jobStatusLabel(job.status)}）：${jobModeLabel(job)} · 账号 ${job.bot_id || '全部已使用账号'} · 游戏 ${jobGamesLabel(job)}。执行前会再次检查访问策略。`
    } else {
      refreshNotice.value = '任务已提交。'
    }
    toast.push(mode === 'check' ? '检查推送任务已提交' : '刷新数据任务已提交', 'success')
    await loadOverview()
  } catch (exc) {
    handleMutationError(exc, '提交刷新任务失败', refreshError)
  } finally {
    refreshBusy.value = false
  }
}

async function runPreview(): Promise<void> {
  previewError.value = ''
  previewBusy.value = true
  try {
    const query = new URLSearchParams({
      game_id: previewGame.value,
      subscription_id: previewSubscription.value,
      diagnostic: String(previewDiagnostic.value),
    })
    const raw = await api.get<unknown>(`/api/game-events/preview?${query.toString()}`)
    preview.value = parsePreview(raw)
  } catch (exc) {
    previewError.value = errorText(exc, '预览缓存失败')
  } finally {
    previewBusy.value = false
  }
}

function previewPrevious(source: SourceRow): void {
  previewGame.value = source.game_id
  previewDiagnostic.value = true
  void runPreview()
}

function previewSubscriptionRow(row: SubscriptionRow): void {
  if (row.games.length) previewGame.value = row.games[0]
  previewDiagnostic.value = false
  previewSubscription.value = row.id
  void runPreview()
}
</script>

<template>
  <section class="game-events-page" data-test="game-events-page">
    <div
      v-if="conflictMessage"
      class="notice error conflict-notice"
      role="alert"
      data-test="game-events-conflict"
    >
      <span><strong>配置版本冲突：</strong>{{ conflictMessage }} 请重新加载后再保存。</span>
      <AppButton size="sm" :disabled="refreshing" data-test="game-events-conflict-reload" @click="reloadAll">
        重新加载
      </AppButton>
    </div>

    <p v-if="loadError" class="notice error" role="alert" data-test="game-events-load-error">
      <span>游戏活动数据加载失败：{{ loadError }}</span>
      <AppButton size="sm" @click="loadOverview({ fillSettings: true })">重试</AppButton>
    </p>

    <p v-if="loading" class="notice" data-test="game-events-loading">正在读取游戏活动…</p>

    <template v-else-if="loaded">
      <div class="page-status" data-test="game-events-summary">
        <div>
          <strong>{{ summaryText }}</strong>
          <p class="hint">{{ runtimeText }}</p>
        </div>
        <AppButton size="sm" :disabled="refreshing" @click="loadOverview()">
          {{ refreshing ? '刷新中…' : '刷新状态' }}
        </AppButton>
      </div>

      <SectionCard
        title="全局设置"
        description="群聊和私聊分别控制；白名单为空时不限制，黑名单始终优先。禁用后保留订阅并暂停查询与投递。"
        icon="⚙"
      >
        <template #actions>
          <span v-if="settingsDirty" class="dirty-badge" data-test="game-settings-dirty">
            有未保存改动
          </span>
          <span v-else class="hint" data-test="game-settings-version">{{ settingsNotice }}</span>
        </template>

        <h3>会话与访问</h3>
        <div class="form-grid">
          <AppSwitch
            v-model="settingsForm.enabled"
            label="全局主动推送"
            data-test="game-setting-enabled"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.group_enabled"
            label="允许群聊使用"
            data-test="game-setting-group-enabled"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.private_enabled"
            label="允许私聊使用"
            data-test="game-setting-private-enabled"
            @update:model-value="markSettingsDirty()"
          />
          <AppField
            id="game-setting-whitelist"
            label="会话白名单"
            hint="每行 group:群号 或 private:QQ号；留空不限制。"
            :error="settingsErrors.whitelist"
          >
            <textarea
              id="game-setting-whitelist"
              v-model="settingsForm.whitelist"
              rows="4"
              placeholder="group:20001"
              data-test="game-setting-whitelist"
              @input="markSettingsDirty('whitelist')"
            />
          </AppField>
          <AppField
            id="game-setting-blacklist"
            label="会话黑名单"
            hint="每行一个；黑名单优先于白名单。"
            :error="settingsErrors.blacklist"
          >
            <textarea
              id="game-setting-blacklist"
              v-model="settingsForm.blacklist"
              rows="4"
              placeholder="group:20001"
              data-test="game-setting-blacklist"
              @input="markSettingsDirty('blacklist')"
            />
          </AppField>
        </div>

        <h3>提醒与展示</h3>
        <div class="form-grid">
          <AppField id="game-setting-poll-minutes" label="轮询间隔（分钟）" :error="settingsErrors.poll_minutes">
            <input
              id="game-setting-poll-minutes"
              v-model="settingsForm.poll_minutes"
              type="number"
              min="15"
              max="180"
              step="1"
              inputmode="numeric"
              data-test="game-setting-poll-minutes"
              @input="markSettingsDirty('poll_minutes')"
            />
          </AppField>
          <AppField
            id="game-setting-thresholds"
            label="结束前提醒（天）"
            hint="例如 7, 3, 1；留空关闭到期提醒。最多 10 档，每档 1–365 天。"
            :error="settingsErrors.thresholds"
          >
            <input
              id="game-setting-thresholds"
              v-model="settingsForm.thresholds"
              data-test="game-setting-thresholds"
              @input="markSettingsDirty('thresholds')"
            />
          </AppField>
          <AppSwitch
            v-model="settingsForm.notify_new"
            label="通知新活动"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.notify_on_subscribe"
            label="订阅时发送活动概览"
            @update:model-value="markSettingsDirty()"
          />
          <AppField id="game-setting-lookahead" label="展示未来多少天内开始的活动" :error="settingsErrors.lookahead_days">
            <input
              id="game-setting-lookahead"
              v-model="settingsForm.lookahead_days"
              type="number"
              min="0"
              max="365"
              step="1"
              inputmode="numeric"
              data-test="game-setting-lookahead"
              @input="markSettingsDirty('lookahead_days')"
            />
          </AppField>
          <AppField id="game-setting-max-new" label="每轮新活动上限" :error="settingsErrors.max_new_per_cycle">
            <input
              id="game-setting-max-new"
              v-model="settingsForm.max_new_per_cycle"
              type="number"
              min="1"
              max="100"
              step="1"
              inputmode="numeric"
              data-test="game-setting-max-new"
              @input="markSettingsDirty('max_new_per_cycle')"
            />
          </AppField>
          <AppSwitch
            v-model="settingsForm.remind_only_active"
            label="仅提醒已经开始的活动"
            @update:model-value="markSettingsDirty()"
          />
          <AppField id="game-setting-cover-mode" label="默认封面模式">
            <Listbox
              v-model="settingsForm.cover_mode"
              :options="COVER_OPTIONS"
              label="默认封面模式"
              data-test="game-setting-cover-mode"
              @update:model-value="markSettingsDirty()"
            />
          </AppField>
          <AppSwitch
            v-model="settingsForm.include_description"
            label="显示活动简介"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.use_forward"
            label="使用合并转发"
            @update:model-value="markSettingsDirty()"
          />
          <AppField id="game-setting-cover-budget" label="每条图片预算（MiB）" :error="settingsErrors.cover_max_total_mb">
            <input
              id="game-setting-cover-budget"
              v-model="settingsForm.cover_max_total_mb"
              type="number"
              min="1"
              max="5"
              step="1"
              inputmode="numeric"
              data-test="game-setting-cover-budget"
              @input="markSettingsDirty('cover_max_total_mb')"
            />
          </AppField>
          <AppField id="game-setting-cover-width" label="封面最大宽度（像素）" :error="settingsErrors.cover_max_width">
            <input
              id="game-setting-cover-width"
              v-model="settingsForm.cover_max_width"
              type="number"
              min="64"
              max="720"
              step="1"
              inputmode="numeric"
              data-test="game-setting-cover-width"
              @input="markSettingsDirty('cover_max_width')"
            />
          </AppField>
        </div>

        <h3>游戏源</h3>
        <div class="form-grid">
          <AppSwitch
            v-model="settingsForm.source_sra"
            label="SRA 日历源"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.source_akedata"
            label="AKEData 终末地源"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.source_prts"
            label="PRTS 明日方舟源"
            @update:model-value="markSettingsDirty()"
          />
          <AppSwitch
            v-model="settingsForm.include_gacha"
            label="包含终末地卡池"
            @update:model-value="markSettingsDirty()"
          />
        </div>

        <h3>紧急私聊</h3>
        <p class="hint">默认关闭。每天上限按每人合计；静默时间使用北京时间，起止相同表示全天可用。</p>
        <div class="form-grid">
          <AppSwitch
            v-model="settingsForm.urgent_enabled"
            label="启用紧急私聊"
            @update:model-value="markSettingsDirty()"
          />
          <AppField id="game-setting-urgent-days" label="结束前多少天进入紧急提醒" :error="settingsErrors.urgent_trigger_days">
            <input
              id="game-setting-urgent-days"
              v-model="settingsForm.urgent_trigger_days"
              type="number"
              min="1"
              max="365"
              step="1"
              inputmode="numeric"
              data-test="game-setting-urgent-days"
              @input="markSettingsDirty('urgent_trigger_days')"
            />
          </AppField>
          <AppField id="game-setting-urgent-repeat" label="重复提醒间隔（分钟）" :error="settingsErrors.urgent_repeat_minutes">
            <input
              id="game-setting-urgent-repeat"
              v-model="settingsForm.urgent_repeat_minutes"
              type="number"
              min="5"
              max="1440"
              step="1"
              inputmode="numeric"
              data-test="game-setting-urgent-repeat"
              @input="markSettingsDirty('urgent_repeat_minutes')"
            />
          </AppField>
          <AppField id="game-setting-urgent-limit" label="每天每人最多消息数" :error="settingsErrors.urgent_daily_limit">
            <input
              id="game-setting-urgent-limit"
              v-model="settingsForm.urgent_daily_limit"
              type="number"
              min="1"
              max="20"
              step="1"
              inputmode="numeric"
              data-test="game-setting-urgent-limit"
              @input="markSettingsDirty('urgent_daily_limit')"
            />
          </AppField>
          <AppField id="game-setting-quiet-start" label="静默开始小时（北京时间）" :error="settingsErrors.quiet_start">
            <input
              id="game-setting-quiet-start"
              v-model="settingsForm.quiet_start"
              type="number"
              min="0"
              max="23"
              step="1"
              inputmode="numeric"
              data-test="game-setting-quiet-start"
              @input="markSettingsDirty('quiet_start')"
            />
          </AppField>
          <AppField id="game-setting-quiet-end" label="静默结束小时（北京时间）" :error="settingsErrors.quiet_end">
            <input
              id="game-setting-quiet-end"
              v-model="settingsForm.quiet_end"
              type="number"
              min="0"
              max="23"
              step="1"
              inputmode="numeric"
              data-test="game-setting-quiet-end"
              @input="markSettingsDirty('quiet_end')"
            />
          </AppField>
        </div>

        <h3>游戏显示名</h3>
        <p class="hint">留空恢复原名，只改变显示。</p>
        <div class="form-grid">
          <AppField
            v-for="game in games"
            :id="`game-alias-${game.id}`"
            :key="game.id"
            :label="game.canonical_name"
          >
            <input
              :id="`game-alias-${game.id}`"
              v-model="settingsForm.aliases[game.id]"
              :maxlength="40"
              :placeholder="game.canonical_name"
              :data-test="`game-alias-${game.id}`"
              @input="markSettingsDirty()"
            />
          </AppField>
        </div>

        <div class="form-actions">
          <AppButton
            variant="primary"
            :disabled="settingsSaving"
            data-test="game-settings-save"
            @click="saveSettings"
          >
            {{ settingsSaving ? '保存中…' : '保存全局设置' }}
          </AppButton>
          <AppButton
            :disabled="settingsSaving || refreshing"
            data-test="game-settings-reload"
            @click="reloadSettings"
          >
            重新加载设置
          </AppButton>
          <span
            v-if="settingsError"
            class="form-error"
            role="alert"
            data-test="game-settings-error"
          >
            {{ settingsError }}
          </span>
          <span v-else class="hint">保存时会检查配置版本，避免覆盖机器人或其他管理员的修改。</span>
        </div>
      </SectionCard>

      <SectionCard
        title="会话订阅"
        description="每条订阅明确绑定机器人账号和群聊 / 私聊目标；被访问策略暂停的目标仍可编辑。"
        icon="◈"
      >
        <template #actions>
          <AppButton size="sm" data-test="game-subscription-new" @click="beginNewSubscription">
            新增订阅
          </AppButton>
        </template>

        <EmptyState
          v-if="!subscriptions.length"
          title="还没有会话订阅"
          description="新增订阅后，机器人会按全局访问策略查询并投递活动。"
          data-test="game-subscriptions-empty"
        />
        <ul v-else class="roster list-reset" data-test="game-subscriptions">
          <li
            v-for="row in subscriptions"
            :key="row.id"
            class="roster-item"
            data-test="game-subscription-row"
          >
            <div class="roster-head">
              <strong>{{ subscriptionTarget(row) }} · Bot {{ row.bot_id }}</strong>
              <span class="pill" :class="row.paused ? 'warn' : row.enabled ? 'ok' : 'bad'">
                {{ row.paused ? '暂停' : row.enabled ? '启用' : '停用' }}
              </span>
            </div>
            <p class="roster-meta">
              {{ gameNames(row.games) }} · {{ botLabel(row) }} · 版本 {{ row.revision }}
            </p>
            <p class="roster-meta">游戏进度：{{ gameStateText(row) }}</p>
            <p v-if="row.paused" class="roster-warn">{{ row.pause_reasons.join('；') }}</p>
            <div class="row-actions">
              <AppButton size="sm" data-test="game-subscription-edit" @click="beginEditSubscription(row)">
                编辑
              </AppButton>
              <AppButton
                size="sm"
                :disabled="rowBusy === `sub:${row.id}`"
                @click="toggleSubscription(row)"
              >
                {{ row.enabled ? '暂停' : '启用' }}
              </AppButton>
              <AppButton size="sm" @click="previewSubscriptionRow(row)">缓存预览</AppButton>
              <AppButton
                size="sm"
                variant="danger"
                :disabled="rowBusy === `sub:${row.id}`"
                @click="deleteSubscription(row)"
              >
                删除
              </AppButton>
            </div>
          </li>
        </ul>

        <div v-if="subEditorOpen" class="editor-panel" data-test="game-subscription-editor">
          <div class="editor-head">
            <h3>{{ subForm.id ? `编辑订阅 · ${kindLabel(subForm.kind)} ${subForm.target_id}` : '新增订阅' }}</h3>
            <span class="hint">{{ subForm.id ? '账号与目标固定；迁移目标请删除后新建。' : '明确填写发送账号与会话目标。' }}</span>
          </div>
          <div class="form-grid">
            <AppField id="game-sub-bot" label="机器人 QQ 号" :hint="botHint">
              <input
                id="game-sub-bot"
                v-model="subForm.bot_id"
                inputmode="numeric"
                autocomplete="off"
                placeholder="明确填写发送账号"
                :disabled="Boolean(subForm.id)"
                data-test="game-sub-bot"
              />
            </AppField>
            <AppField id="game-sub-kind" label="会话类型">
              <Listbox
                v-model="subForm.kind"
                :options="KIND_OPTIONS"
                label="会话类型"
                :disabled="Boolean(subForm.id)"
              />
            </AppField>
            <AppField :id="'game-sub-target'" :label="subTargetLabel">
              <input
                id="game-sub-target"
                v-model="subForm.target_id"
                inputmode="numeric"
                autocomplete="off"
                :disabled="Boolean(subForm.id)"
                data-test="game-sub-target"
              />
            </AppField>
            <AppField id="game-sub-enabled" label="订阅开关">
              <AppSwitch v-model="subForm.enabled" label="启用该订阅" />
            </AppField>
          </div>
          <h3>订阅游戏</h3>
          <div class="choices" role="group" aria-label="订阅游戏" data-test="game-sub-games">
            <label v-for="game in games" :key="game.id" class="choice">
              <input
                v-model="subForm.games"
                type="checkbox"
                :value="game.id"
                :data-test="`game-sub-game-${game.id}`"
              />
              <span>{{ game.name }}</span>
            </label>
          </div>
          <div class="form-grid">
            <AppField id="game-sub-threshold-mode" label="提醒档位">
              <Listbox
                v-model="subForm.thresholdMode"
                :options="THRESHOLD_MODE_OPTIONS"
                label="订阅提醒档位"
              />
            </AppField>
            <AppField
              id="game-sub-thresholds"
              label="自定义天数"
              hint="最多 10 档，每档 1–365 天。新活动通知由全局开关控制。"
              :error="subFieldErrors.thresholds"
            >
              <input
                id="game-sub-thresholds"
                v-model="subForm.thresholds"
                :disabled="subForm.thresholdMode !== 'custom'"
                placeholder="7, 3, 1"
                data-test="game-sub-thresholds"
              />
            </AppField>
            <AppField id="game-sub-cover" label="封面模式">
              <Listbox
                v-model="subForm.cover_mode"
                :options="SUBSCRIPTION_COVER_OPTIONS"
                label="订阅封面模式"
              />
            </AppField>
            <AppField
              id="game-sub-include"
              label="包含关键词"
              hint="每行一个；留空不过滤。名称、描述、标签至少命中一个。"
            >
              <textarea
                id="game-sub-include"
                v-model="subForm.include_keywords"
                rows="3"
                placeholder="每行一个"
                data-test="game-sub-include"
              />
            </AppField>
            <AppField id="game-sub-exclude" label="排除关键词" hint="每行一个；命中即排除。">
              <textarea
                id="game-sub-exclude"
                v-model="subForm.exclude_keywords"
                rows="3"
                placeholder="每行一个"
                data-test="game-sub-exclude"
              />
            </AppField>
          </div>
          <p class="hint">新加游戏会进入初始化，按全局设置发送概览并建立提醒基线。</p>
          <div class="form-actions">
            <AppButton
              variant="primary"
              :disabled="subSaving"
              data-test="game-sub-save"
              @click="saveSubscription"
            >
              {{ subSaving ? '保存中…' : '保存订阅' }}
            </AppButton>
            <AppButton :disabled="subSaving" data-test="game-sub-reset" @click="resetSubscriptionEditor">
              清空并新增
            </AppButton>
            <span v-if="subError" class="form-error" role="alert" data-test="game-sub-error">
              {{ subError }}
            </span>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        title="紧急私聊目标"
        description="独立指定用户与游戏范围，不自动合并群订阅；本人私聊或来源会话被禁用时暂停。"
        icon="⚑"
      >
        <template #actions>
          <AppButton size="sm" data-test="game-urgent-new" @click="beginNewUrgent">
            新增紧急目标
          </AppButton>
        </template>

        <EmptyState
          v-if="!urgentTargets.length"
          title="还没有紧急私聊目标"
          description="紧急提醒默认关闭，启用后只投递明确指定的用户与游戏。"
          data-test="game-urgent-empty"
        />
        <ul v-else class="roster list-reset" data-test="game-urgent-targets">
          <li
            v-for="row in urgentTargets"
            :key="`${row.bot_id}:${row.user_id}`"
            class="roster-item"
            data-test="game-urgent-row"
          >
            <div class="roster-head">
              <strong>QQ {{ row.user_id }} · Bot {{ row.bot_id }}</strong>
              <span class="pill" :class="row.paused ? 'warn' : row.enabled ? 'ok' : 'bad'">
                {{ row.paused ? '暂停' : row.enabled ? '启用' : '停用' }}
              </span>
            </div>
            <p class="roster-meta">
              {{ gameNames(row.games) }} · {{ botLabel(row) }} · 来源
              {{ row.origin_session || '直接设置' }} · 版本 {{ row.revision }}
            </p>
            <p v-if="row.paused" class="roster-warn">{{ row.pause_reasons.join('；') }}</p>
            <div class="row-actions">
              <AppButton size="sm" @click="beginEditUrgent(row)">编辑</AppButton>
              <AppButton
                size="sm"
                :disabled="rowBusy === `urgent:${row.bot_id}:${row.user_id}`"
                @click="toggleUrgent(row)"
              >
                {{ row.enabled ? '暂停' : '启用' }}
              </AppButton>
              <AppButton
                size="sm"
                variant="danger"
                :disabled="rowBusy === `urgent:${row.bot_id}:${row.user_id}`"
                @click="deleteUrgent(row)"
              >
                删除
              </AppButton>
            </div>
          </li>
        </ul>

        <div v-if="urgentEditorOpen" class="editor-panel" data-test="game-urgent-editor">
          <div class="editor-head">
            <h3>{{ urgentForm.editing ? `编辑紧急目标 · QQ ${urgentForm.user_id}` : '新增紧急目标' }}</h3>
            <span class="hint">账号与接收人固定；删除后可重建。</span>
          </div>
          <div class="form-grid">
            <AppField id="game-urgent-bot" label="机器人 QQ 号" :hint="botHint">
              <input
                id="game-urgent-bot"
                v-model="urgentForm.bot_id"
                inputmode="numeric"
                autocomplete="off"
                :disabled="urgentForm.editing"
                data-test="game-urgent-bot"
              />
            </AppField>
            <AppField id="game-urgent-user" label="接收人 QQ 号">
              <input
                id="game-urgent-user"
                v-model="urgentForm.user_id"
                inputmode="numeric"
                autocomplete="off"
                :disabled="urgentForm.editing"
                data-test="game-urgent-user"
              />
            </AppField>
            <AppField
              id="game-urgent-origin"
              label="来源会话（可选）"
              hint="group:群号 或 private:QQ号；来源被禁用后该目标也会暂停。"
            >
              <input
                id="game-urgent-origin"
                v-model="urgentForm.origin_session"
                placeholder="group:20001"
                data-test="game-urgent-origin"
              />
            </AppField>
            <AppField id="game-urgent-enabled" label="目标开关">
              <AppSwitch v-model="urgentForm.enabled" label="启用该目标" />
            </AppField>
            <AppField id="game-urgent-include" label="包含关键词" hint="每行一个；留空不过滤。">
              <textarea
                id="game-urgent-include"
                v-model="urgentForm.include_keywords"
                rows="3"
                data-test="game-urgent-include"
              />
            </AppField>
            <AppField id="game-urgent-exclude" label="排除关键词" hint="每行一个；命中即排除。">
              <textarea
                id="game-urgent-exclude"
                v-model="urgentForm.exclude_keywords"
                rows="3"
                data-test="game-urgent-exclude"
              />
            </AppField>
          </div>
          <h3>提醒游戏</h3>
          <div class="choices" role="group" aria-label="紧急提醒游戏" data-test="game-urgent-games">
            <label v-for="game in games" :key="game.id" class="choice">
              <input
                v-model="urgentForm.games"
                type="checkbox"
                :value="game.id"
                :data-test="`game-urgent-game-${game.id}`"
              />
              <span>{{ game.name }}</span>
            </label>
          </div>
          <p class="hint">目标是否可投递同时取决于全局与访问策略。</p>
          <div class="form-actions">
            <AppButton
              variant="primary"
              :disabled="urgentSaving"
              data-test="game-urgent-save"
              @click="saveUrgent"
            >
              {{ urgentSaving ? '保存中…' : '保存紧急目标' }}
            </AppButton>
            <AppButton :disabled="urgentSaving" data-test="game-urgent-reset" @click="resetUrgentEditor">
              清空并新增
            </AppButton>
            <span v-if="urgentError" class="form-error" role="alert" data-test="game-urgent-error">
              {{ urgentError }}
            </span>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        title="数据源与任务"
        description="刷新数据只更新缓存；检查推送由指定机器人按当前访问策略处理，不强制重发已经通知的活动。"
        icon="↻"
      >
        <template #actions>
          <AppButton size="sm" :disabled="refreshing" @click="loadOverview()">刷新状态</AppButton>
        </template>

        <h3>数据源</h3>
        <EmptyState
          v-if="!sources.length"
          title="暂无数据源状态"
          description="刷新数据任务完成后会在这里显示每个游戏源的缓存与错误。"
          data-test="game-sources-empty"
        />
        <ul v-else class="roster list-reset" data-test="game-sources">
          <li
            v-for="source in sources"
            :key="source.game_id"
            class="roster-item"
            data-test="game-source-row"
          >
            <div class="roster-head">
              <strong>
                {{ gameName(source.game_id) }} · {{ source.source.toUpperCase() }} ·
                {{ sourceState(source) }}
              </strong>
            </div>
            <p class="roster-meta">
              成功核验 {{ formatClock(source.checked_at) }} · 内容获取
              {{ formatClock(source.fetched_at) }} · 有效 {{ source.valid_count }} / 过期
              {{ source.expired_count }} / 无效 {{ source.invalid_count }} · 版本
              {{ source.version || '—' }}
            </p>
            <p v-if="source.backoff_until" class="hint">退避至 {{ formatClock(source.backoff_until) }}</p>
            <p v-if="source.warning" class="hint">{{ source.warning }}</p>
            <p v-if="source.error" class="form-error">{{ source.error }}</p>
            <div v-if="source.has_previous" class="row-actions">
              <AppButton size="sm" @click="previewPrevious(source)">上次非空快照（诊断）</AppButton>
            </div>
          </li>
        </ul>

        <h3>刷新与检查</h3>
        <div class="form-grid">
          <AppField id="game-refresh-game" label="游戏范围">
            <Listbox
              v-model="refreshGame"
              :options="refreshGameOptions"
              label="刷新游戏范围"
              data-test="game-refresh-game"
            />
          </AppField>
          <AppField
            id="game-refresh-bot"
            label="执行账号"
            hint="检查推送时必须填写明确的机器人 QQ 号。"
          >
            <input
              id="game-refresh-bot"
              v-model="refreshBot"
              inputmode="numeric"
              autocomplete="off"
              placeholder="检查推送时必填"
              data-test="game-refresh-bot"
            />
          </AppField>
        </div>
        <div class="form-actions">
          <AppButton :disabled="refreshBusy" data-test="game-refresh-data" @click="queueRefresh('data')">
            刷新数据
          </AppButton>
          <AppButton
            variant="primary"
            :disabled="refreshBusy"
            data-test="game-check-push"
            @click="queueRefresh('check')"
          >
            检查并推送
          </AppButton>
          <span
            v-if="refreshError"
            class="form-error"
            role="alert"
            data-test="game-refresh-error"
          >
            {{ refreshError }}
          </span>
          <span
            v-else-if="refreshNotice"
            class="hint"
            role="status"
            data-test="game-refresh-notice"
          >
            {{ refreshNotice }}
          </span>
          <span v-else class="hint">刷新请求会合并排队，完成后至少间隔 60 秒再提交。</span>
        </div>

        <h3>最近任务</h3>
        <EmptyState
          v-if="!jobs.length"
          title="暂无任务记录"
          description="提交刷新或检查请求后，任务会在这里显示状态与结果。"
          data-test="game-jobs-empty"
        />
        <ul v-else class="roster list-reset" data-test="game-jobs">
          <li v-for="job in jobs" :key="job.id" class="roster-item" data-test="game-job-row">
            <div class="roster-head">
              <strong>{{ jobModeLabel(job) }} · {{ jobStatusLabel(job.status) }}</strong>
              <span class="pill">{{ job.id.slice(0, 8) }}</span>
            </div>
            <p class="roster-meta">
              {{ formatClock(job.created_at) }} · Bot {{ job.bot_id || '数据任务' }} ·
              {{ jobGamesLabel(job) }}
            </p>
            <p v-if="job.error" class="form-error">{{ job.error }}</p>
            <p v-if="jobResultText(job)" class="hint job-result">{{ jobResultText(job) }}</p>
          </li>
        </ul>
      </SectionCard>

      <SectionCard
        title="缓存预览"
        description="只查看已有缓存，最多 30 项；选择订阅可应用该会话的过滤条件。"
        icon="◎"
      >
        <div class="form-grid">
          <AppField id="game-preview-game" label="游戏">
            <Listbox
              v-model="previewGame"
              :options="previewGameOptions"
              label="预览游戏"
              data-test="game-preview-game"
            />
          </AppField>
          <AppField id="game-preview-subscription" label="应用订阅过滤">
            <Listbox
              v-model="previewSubscription"
              :options="previewSubscriptionOptions"
              label="预览订阅"
              data-test="game-preview-subscription"
            />
          </AppField>
        </div>
        <div class="form-actions">
          <AppSwitch v-model="previewDiagnostic" label="上次非空快照（仅诊断）" />
          <AppButton :disabled="previewBusy" data-test="game-preview-run" @click="runPreview">
            {{ previewBusy ? '预览中…' : '预览缓存' }}
          </AppButton>
        </div>
        <p class="hint" data-test="game-preview-state">{{ previewStateText }}</p>
        <p v-if="previewError" class="form-error" role="alert" data-test="game-preview-error">
          {{ previewError }}
        </p>
        <EmptyState
          v-if="preview && !previewEvents.length"
          title="没有匹配的活动"
          description="当前缓存中没有符合过滤条件且尚未结束的活动。"
          data-test="game-preview-empty"
        />
        <ul
          v-else-if="previewEvents.length"
          class="roster list-reset"
          data-test="game-preview-events"
        >
          <li
            v-for="event in previewEvents"
            :key="event.uid || `${event.name}-${event.end}`"
            class="roster-item"
            data-test="game-preview-event"
          >
            <div class="roster-head">
              <strong>{{ event.name }}</strong>
            </div>
            <p class="roster-meta">
              {{ event.start ? `开始 ${formatClock(event.start)} · ` : '' }}结束
              {{ formatClock(event.end) }}
            </p>
            <p v-if="event.tags.length" class="hint">{{ event.tags.join(' / ') }}</p>
            <p v-if="event.description" class="event-description">{{ event.description }}</p>
            <p
              v-for="extra in event.extra_times"
              :key="`${extra.label}-${extra.at}`"
              class="hint"
            >
              {{ extra.label }}：{{ formatClock(extra.at) }}
            </p>
            <div v-if="httpUrl(event.url) || httpUrl(event.cover)" class="row-actions">
              <a
                v-if="httpUrl(event.url)"
                :href="httpUrl(event.url) ?? undefined"
                target="_blank"
                rel="noopener noreferrer"
              >
                详情 ↗
              </a>
              <a
                v-if="httpUrl(event.cover)"
                :href="httpUrl(event.cover) ?? undefined"
                target="_blank"
                rel="noopener noreferrer"
              >
                原站封面 ↗
              </a>
            </div>
          </li>
        </ul>
      </SectionCard>

      <SectionCard
        title="最近投递记录"
        :description="deliveryCountsText"
        icon="⇢"
      >
        <EmptyState
          v-if="!deliveries.length"
          title="还没有投递记录"
          description="机器人成功、失败或被策略拦截的投递会出现在这里，最近最多 50 条。"
          data-test="game-deliveries-empty"
        />
        <ul v-else class="roster list-reset" data-test="game-deliveries">
          <li
            v-for="delivery in deliveries"
            :key="delivery.id"
            class="roster-item"
            data-test="game-delivery-row"
          >
            <div class="roster-head">
              <strong>
                <span class="pill" :class="deliveryTone(delivery.status)">
                  {{ deliveryStatusLabel(delivery.status) }}
                </span>
                {{ gameName(delivery.game_id) }} ·
                {{ delivery.kind === 'group' ? '群聊' : '私聊' }} {{ delivery.target_id }}
              </strong>
            </div>
            <p class="roster-meta">{{ formatClock(delivery.at) }} · Bot {{ delivery.bot_id }}</p>
            <p v-if="delivery.detail" class="form-error">{{ delivery.detail }}</p>
          </li>
        </ul>
      </SectionCard>
    </template>
  </section>
</template>

<style scoped>
.game-events-page {
  display: grid;
  gap: var(--gap-card);
}

.conflict-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.page-status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.page-status p {
  margin: 4px 0 0;
}

.game-events-page h3 {
  margin: 18px 0 10px;
  font-size: var(--fs-14);
}

.game-events-page h3:first-child {
  margin-top: 0;
}

.dirty-badge {
  display: inline-flex;
  align-items: center;
  min-height: 26px;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: var(--fs-12);
}

.roster {
  display: grid;
  gap: 10px;
}

.roster-item {
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2, transparent);
}

.roster-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.roster-head strong {
  min-width: 0;
  overflow-wrap: anywhere;
}

.roster-meta {
  margin: 5px 0 0;
  color: var(--text-7);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.roster-warn {
  margin: 6px 0 0;
  color: var(--danger);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.row-actions a {
  color: var(--accent);
  font-size: var(--fs-12);
}

.pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: var(--fs-12);
  background: var(--accent-soft, rgba(80, 160, 255, 0.16));
  color: var(--accent, inherit);
  overflow-wrap: anywhere;
}

.pill.ok {
  background: var(--success-bg, rgba(60, 170, 100, 0.16));
  color: var(--success, inherit);
}

.pill.warn {
  background: var(--warn-bg, rgba(220, 170, 60, 0.18));
  color: var(--warn, inherit);
}

.pill.bad {
  background: var(--danger-bg, rgba(220, 80, 80, 0.16));
  color: var(--danger, inherit);
}

.editor-panel {
  min-width: 0;
  margin-top: 16px;
  padding: 14px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-10);
  background: var(--surface-2);
}

.editor-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.editor-head h3 {
  margin: 0;
}

.editor-panel .form-grid {
  margin-top: 12px;
}

.choices {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 8px;
}

.choice {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
}

.choice span {
  overflow-wrap: anywhere;
}

.form-error {
  color: var(--danger);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.job-result {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.event-description {
  margin: 6px 0 0;
  color: var(--text-6);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

@media (max-width: 600px) {
  .page-status {
    align-items: flex-start;
  }

  .roster-head,
  .editor-head {
    flex-direction: column;
  }
}
</style>
