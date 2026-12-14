<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import AppButton from '../../components/ui/AppButton.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import StatusDot from '../../components/ui/StatusDot.vue'
import type { ListboxOption } from '../../components/ui/types'
import { useToast } from '../../composables/useToast'
import { useConfirm } from '../../composables/useConfirm'

type TabKey = 'runtime' | 'conversations' | 'update'

type LogSource = {
  name: string
  label: string
  available: boolean
  path: string
}

type LogResponse = {
  name: string
  label: string
  path: string
  available: boolean
  lines: string[]
  size: number
  modified: string
  truncated: boolean
  sources: LogSource[]
}

type ConversationItem = {
  id: number
  time: string
  userid: string
  groupid: string
  message: string
  respond: string
  profile: string
  scope: string
}

type ConversationAccountFilter = {
  requested?: string
  available: boolean
  reason?: string | null
  message?: string
  column?: string
}

type ConversationAttribution = {
  available: boolean
  reason?: string | null
  message?: string
}

type ConversationsResponse = {
  available: boolean
  reason: string | null
  items: ConversationItem[]
  next_before: string | null
  profiles: string[]
  limit: number
  account_filter?: ConversationAccountFilter
  attribution?: ConversationAttribution
}

type UpdateEvent = {
  stage: string
  ok: boolean
  at?: string | null
  code?: string | null
  message?: string | null
  error?: { code?: string | null; message?: string | null } | null
  rolled_back?: boolean | null
}

type ManifestInfo = {
  available: boolean
  reason?: string | null
  message?: string | null
  version?: string | null
  commit?: string | null
  built_at?: string | null
}

type VersionAgreement = {
  available?: boolean
  reason?: string | null
  version?: string | null
  commit?: string | null
  built_at?: string | null
  checks?: Record<string, boolean | null> | null
  commit_matches?: boolean | null
  mismatched?: string[]
  missing?: string[]
  ok?: boolean
}

type UpdateResponse = {
  status?: string | null
  version?: string | null
  restart_available?: boolean | null
  available?: boolean | null
  reason?: string | null
  branch?: string | null
  head?: string | null
  short?: string | null
  upstream?: string | null
  dirty?: boolean | null
  ahead?: number | null
  behind?: number | null
  can_apply?: boolean | null
  changed?: string[] | null
  commits?: string[] | null
  requirements_changed?: boolean | null
  migration_changed?: boolean | null
  requirements_sha256?: string | null
  migration_sha256?: string | null
  manifest?: ManifestInfo | null
  agreement?: VersionAgreement | null
  events?: UpdateEvent[] | null
  supervisor?: {
    status?: string | null
    phase?: string | null
    failed_phase?: string | null
    rolled_back?: boolean | null
    updated?: boolean | null
    error?: { code?: string | null; message?: string | null } | null
    events?: UpdateEvent[] | null
  } | null
}

type VersionResponse = {
  manifest?: ManifestInfo | null
  agreement?: VersionAgreement | null
}

type LiveState = 'connecting' | 'live' | 'polling' | 'closed'
type Tone = 'good' | 'warn' | 'bad' | 'unknown'

const TABS: Array<{ key: TabKey; label: string }> = [
  { key: 'runtime', label: '运行日志' },
  { key: 'conversations', label: '沟通日志' },
  { key: 'update', label: '更新状态' },
]

const TAIL_OPTIONS: ListboxOption[] = [100, 200, 500, 1000, 2000].map((value) => ({
  value: String(value),
  label: `${value} 行`,
}))

const SCOPE_OPTIONS: ListboxOption[] = [
  { value: '', label: '全部' },
  { value: 'group', label: '群聊' },
  { value: 'private', label: '私聊' },
]

const CONVERSATION_REASONS: Record<string, string> = {
  db_unavailable: '沟通数据库不存在或无法打开，暂无可查询的记录。',
  schema_mismatch: '沟通数据库结构不匹配，请确认 Bot 数据版本。',
}

const UPDATE_REASONS: Record<string, string> = {
  NOT_A_GIT_CHECKOUT: '当前部署不是 Git 检出，无法检查远端更新。',
  GIT_UNAVAILABLE: '服务器无法调用 Git，更新检查不可用。',
  GIT_FAILED: 'Git 操作失败，请检查检出目录与远端配置。',
  NO_UPSTREAM: '当前分支没有配置上游分支，无法检查远端更新。',
  TIMEOUT: '远端检查超时，请稍后重试。',
  LOCAL_CHANGES: '工作区存在未提交的改动，已拒绝更新。',
  DIVERGED: '本地分支与远端已经分叉，无法快进更新。',
}

const MAX_LOG_BUFFER = 2000
const RUNTIME_FALLBACK_MS = 2000
const CONVERSATION_POLL_MS = 10000

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const tab = ref<TabKey>('runtime')

const logName = ref('nonebot.log')
const logTail = ref(200)
const logKeyword = ref('')
const logSources = ref<LogSource[]>([])
const logData = ref<LogResponse | null>(null)
const logLines = ref<string[]>([])
const logError = ref('')
const logLoading = ref(false)
const liveState = ref<LiveState>('closed')

const convData = ref<ConversationsResponse | null>(null)
const convItems = ref<ConversationItem[]>([])
const convProfiles = ref<string[]>([])
const convScope = ref('')
const convProfile = ref('')
const convKeyword = ref('')
const convAccount = ref('')
const convSince = ref('')
const convUntil = ref('')
const convAppliedKeyword = ref('')
const convAppliedAccount = ref('')
const convAppliedSince = ref('')
const convAppliedUntil = ref('')
const convNextBefore = ref<string | null>(null)
const convExtended = ref(false)
const convError = ref('')
const convLoading = ref(false)
const convLoadingMore = ref(false)

const updateData = ref<UpdateResponse | null>(null)
const updateError = ref('')
const updateLoading = ref(false)
const updateChecking = ref(false)
const updateApplying = ref(false)

let disposed = false
let runtimeSeq = 0
let runtimeAbort: AbortController | null = null
let runtimePollBusy = false
let eventSource: EventSource | null = null
let fallbackTimer: number | undefined

let convSeq = 0
let convReset: AbortController | null = null
let convPoll: AbortController | null = null
let conversationTimer: number | undefined

let updateSeq = 0
let updateAbort: AbortController | null = null

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function numeric(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function formatBytes(value: unknown): string {
  const number = numeric(value)
  if (number === null || number < 0) return '暂不可用'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = number
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${index === 0 ? Math.round(size) : Math.round(size * 10) / 10} ${units[index]}`
}

const sourceOptions = computed<ListboxOption[]>(() =>
  logSources.value.map((source) => ({
    value: source.name,
    label: source.label || source.name,
    description: source.available ? source.path || source.name : '文件不可用',
    disabled: !source.available,
  })),
)

const visibleLines = computed(() => {
  const keyword = logKeyword.value.trim().toLowerCase()
  if (!keyword) return logLines.value
  return logLines.value.filter((line) => line.toLowerCase().includes(keyword))
})

const liveLabel = computed(() => {
  if (logData.value && logData.value.available === false) return '不可用'
  if (liveState.value === 'connecting') return '连接中'
  if (liveState.value === 'live') return '实时'
  if (liveState.value === 'polling') return '轮询中'
  return '已暂停'
})

const liveTone = computed<Tone>(() => {
  if (liveState.value === 'live') return 'good'
  if (liveState.value === 'connecting' || liveState.value === 'polling') return 'warn'
  return 'unknown'
})

const scopeOptions = SCOPE_OPTIONS

const profileOptions = computed<ListboxOption[]>(() => {
  const profiles = [...convProfiles.value]
  if (convProfile.value && !profiles.includes(convProfile.value)) profiles.push(convProfile.value)
  return [
    { value: '', label: '全部' },
    ...profiles.map((profile) => ({ value: profile, label: profile })),
  ]
})

const convSummary = computed(() => {
  if (!convData.value) return '尚未读取沟通记录'
  if (convData.value.available === false) return '沟通记录暂不可用'
  return `已加载 ${convItems.value.length} 条记录`
})

const convAccountNotice = computed(() => {
  const filter = convData.value?.account_filter
  if (!filter || filter.available !== false) return ''
  const message = filter.message || '沟通数据库没有 Bot 账号列，无法按账号筛选。'
  return filter.reason ? `${message}（${filter.reason}）` : message
})

const convAttributionNotice = computed(() => {
  const attribution = convData.value?.attribution
  if (!attribution || attribution.available !== false) return ''
  const message =
    attribution.message || '无法可靠关联助手事件，这里不推断插件或助手归属。'
  return attribution.reason ? `${message}（${attribution.reason}）` : message
})

const updateCommits = computed(() => stringList(updateData.value?.commits))
const updateChanged = computed(() => stringList(updateData.value?.changed))
const updateEvents = computed<UpdateEvent[]>(() => {
  const top = updateData.value?.events
  if (Array.isArray(top) && top.length) return top
  const nested = updateData.value?.supervisor?.events
  return Array.isArray(nested) ? nested : []
})
const updateManifest = computed<ManifestInfo | null>(() => updateData.value?.manifest ?? null)
const updateAgreement = computed<VersionAgreement | null>(() => updateData.value?.agreement ?? null)
const updateAgreementChecks = computed<Record<string, boolean | null>>(
  () => updateAgreement.value?.checks ?? {},
)
const canApplyUpdate = computed(
  () => updateData.value?.restart_available === true && updateData.value?.can_apply !== false,
)

function shortHash(value: unknown): string {
  const hash = text(value)
  return hash ? hash.slice(0, 12) : ''
}

function eventTone(event: UpdateEvent): Tone {
  if (event.ok) return 'good'
  return event.rolled_back ? 'warn' : 'bad'
}

function eventLabel(event: UpdateEvent): string {
  const stage = text(event.stage) || '未知阶段'
  if (!event.ok) {
    const reason = text(event.error?.message) || text(event.message) || text(event.code)
    return reason ? `${stage} · ${reason}` : stage
  }
  return stage
}

function agreementText(value: boolean | null | undefined): string {
  if (value === true) return '一致'
  if (value === false) return '不一致'
  return '无法确认'
}

const updateDiffText = computed(() => {
  const data = updateData.value
  if (!data) return '暂不可用'
  if (data.available === false) return '暂不可用'
  const behind = numeric(data.behind)
  const ahead = numeric(data.ahead)
  if (behind === null && ahead === null) return '尚未检查远端'
  const parts: string[] = []
  if (behind !== null && behind > 0) parts.push(`落后 ${behind} 个提交`)
  if (ahead !== null && ahead > 0) parts.push(`领先 ${ahead} 个提交`)
  return parts.length ? parts.join(' · ') : '与远端一致'
})

const updateCommitsHint = computed(() => {
  const data = updateData.value
  if (!data) return ''
  if (data.available === false) return '当前部署无法读取远端提交。'
  if (numeric(data.behind) === null) return '点击“检查更新”读取远端提交。'
  return '远端没有待拉取的提交。'
})

const updateChangedHint = computed(() => {
  const data = updateData.value
  if (!data) return ''
  if (data.available === false) return '当前部署无法读取远端变更。'
  if (numeric(data.behind) === null) return '点击“检查更新”读取远端变更。'
  return '远端分支没有文件变化。'
})

const updateDirtyText = computed(() => {
  const dirty = updateData.value?.dirty
  if (dirty === true) return '有未提交改动'
  if (dirty === false) return '干净'
  return '未知'
})

function conversationReason(reason: unknown): string {
  const code = text(reason)
  if (CONVERSATION_REASONS[code]) return CONVERSATION_REASONS[code]
  return code ? `沟通日志暂不可用（${code}）。` : '沟通日志暂不可用。'
}

function updateReason(reason: unknown): string {
  const code = text(reason)
  if (UPDATE_REASONS[code]) return UPDATE_REASONS[code]
  return code ? `当前无法检查更新（${code}）。` : '当前环境无法检查更新。'
}

function scopeLabel(scope: unknown): string {
  const value = text(scope)
  if (value === 'group') return '群聊'
  if (value === 'private') return '私聊'
  return value || '未知范围'
}

function conversationTarget(item: ConversationItem): string {
  if (item.scope === 'private') return `用户 ${item.userid || '未知'}`
  const parts: string[] = []
  if (item.groupid) parts.push(`群 ${item.groupid}`)
  if (item.userid) parts.push(`用户 ${item.userid}`)
  return parts.join(' · ') || '来源未知'
}

function mergeConversationItems(
  existing: ConversationItem[],
  incoming: ConversationItem[],
): ConversationItem[] {
  const seen = new Set<number>()
  const merged: ConversationItem[] = []
  for (const item of [...incoming, ...existing]) {
    if (!item || typeof item !== 'object') continue
    const id = Number(item.id)
    if (!Number.isFinite(id) || seen.has(id)) continue
    seen.add(id)
    merged.push({ ...item, id })
  }
  merged.sort((a, b) => {
    if (a.time === b.time) return b.id - a.id
    return a.time < b.time ? 1 : -1
  })
  return merged
}

function applyLogData(data: LogResponse) {
  logData.value = data
  logLines.value = Array.isArray(data.lines) ? data.lines : []
  if (Array.isArray(data.sources)) logSources.value = data.sources
}

function appendLine(line: string) {
  if (typeof line !== 'string') return
  logLines.value.push(line)
  const limit = Math.min(MAX_LOG_BUFFER, Math.max(1, logTail.value))
  if (logLines.value.length > limit) {
    logLines.value.splice(0, logLines.value.length - limit)
  }
}

function stopSse() {
  const source = eventSource
  eventSource = null
  source?.close()
}

function stopFallbackPoll() {
  if (fallbackTimer !== undefined) {
    window.clearInterval(fallbackTimer)
    fallbackTimer = undefined
  }
}

function stopRuntime() {
  runtimeSeq += 1
  runtimeAbort?.abort()
  runtimeAbort = null
  logLoading.value = false
  runtimePollBusy = false
  stopSse()
  stopFallbackPoll()
  liveState.value = 'closed'
}

async function loadLog(seq: number): Promise<boolean> {
  if (disposed || document.hidden || tab.value !== 'runtime' || seq !== runtimeSeq) return false
  runtimeAbort?.abort()
  const controller = new AbortController()
  runtimeAbort = controller
  logLoading.value = true
  try {
    const path = `/api/logs?name=${encodeURIComponent(logName.value)}&tail=${logTail.value}`
    const data = await api.get<LogResponse>(path, controller.signal)
    if (disposed || controller.signal.aborted || seq !== runtimeSeq) return false
    applyLogData(data)
    logError.value = ''
    return true
  } catch (exc) {
    if (disposed || controller.signal.aborted || seq !== runtimeSeq) return false
    logError.value = errorText(exc, '运行日志暂不可用')
    return false
  } finally {
    if (runtimeAbort === controller) {
      runtimeAbort = null
      logLoading.value = false
    }
  }
}

function connectStream(seq: number) {
  if (disposed || document.hidden || tab.value !== 'runtime' || seq !== runtimeSeq) return
  if (logData.value?.available === false) {
    liveState.value = 'closed'
    return
  }
  stopSse()
  liveState.value = 'connecting'
  const source = new EventSource(`/api/logs/stream?name=${encodeURIComponent(logName.value)}`)
  eventSource = source

  source.addEventListener('line', (event) => {
    if (eventSource !== source || seq !== runtimeSeq) return
    try {
      const payload = JSON.parse((event as MessageEvent<string>).data) as { line?: unknown }
      if (typeof payload.line === 'string') appendLine(payload.line)
      liveState.value = 'live'
    } catch {
      // Ignore malformed SSE payloads; the next event may still be valid.
    }
  })

  source.onopen = () => {
    if (eventSource !== source || seq !== runtimeSeq) return
    liveState.value = 'live'
    stopFallbackPoll()
  }

  source.onerror = () => {
    if (eventSource !== source || seq !== runtimeSeq) return
    stopSse()
    liveState.value = 'polling'
    startFallbackPoll()
  }
}

function startFallbackPoll() {
  if (fallbackTimer !== undefined) return
  fallbackTimer = window.setInterval(() => {
    void pollLog()
  }, RUNTIME_FALLBACK_MS)
}

async function pollLog() {
  if (disposed || document.hidden || tab.value !== 'runtime') return
  if (runtimePollBusy) return
  runtimePollBusy = true
  const seq = runtimeSeq
  const name = logName.value
  const tail = logTail.value
  try {
    const path = `/api/logs?name=${encodeURIComponent(name)}&tail=${tail}`
    const data = await api.get<LogResponse>(path)
    if (
      disposed ||
      document.hidden ||
      tab.value !== 'runtime' ||
      seq !== runtimeSeq ||
      name !== logName.value ||
      tail !== logTail.value
    ) {
      return
    }
    applyLogData(data)
    logError.value = ''
  } catch (exc) {
    if (!disposed && seq === runtimeSeq) {
      logError.value = errorText(exc, '运行日志轮询失败')
    }
  } finally {
    runtimePollBusy = false
  }
}

async function startRuntime() {
  if (disposed || document.hidden || tab.value !== 'runtime') return
  stopSse()
  stopFallbackPoll()
  runtimeSeq += 1
  const seq = runtimeSeq
  liveState.value = 'connecting'
  const ok = await loadLog(seq)
  if (!ok || disposed || document.hidden || tab.value !== 'runtime' || seq !== runtimeSeq) {
    if (!disposed && !document.hidden && tab.value === 'runtime' && seq === runtimeSeq) {
      liveState.value = 'closed'
    }
    return
  }
  connectStream(seq)
}

function changeSource(value: string) {
  if (!value || value === logName.value) return
  logName.value = value
  logData.value = null
  logLines.value = []
  logError.value = ''
  void startRuntime()
}

function changeTail(value: string) {
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return
  const next = Math.min(MAX_LOG_BUFFER, Math.max(1, Math.trunc(parsed)))
  if (next === logTail.value) return
  logTail.value = next
  void startRuntime()
}

function refreshRuntime() {
  void startRuntime()
}

async function copyLog() {
  const content = visibleLines.value.join('\n')
  if (!content) return
  if (!navigator.clipboard?.writeText) {
    toast.push('当前浏览器不支持剪贴板，请使用下载', 'error')
    return
  }
  try {
    await navigator.clipboard.writeText(content)
    toast.push('已复制当前日志', 'success')
  } catch {
    toast.push('复制失败，请检查浏览器剪贴板权限', 'error')
  }
}

function downloadLog() {
  const content = visibleLines.value.join('\n')
  if (!content) return
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  const stamp = new Date().toISOString().replace(/[:.]/g, '-')
  anchor.href = url
  anchor.download = `${logName.value.replace(/[^a-zA-Z0-9._-]/g, '_')}-${stamp}.log`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}

function conversationPath(before: string | null): string {
  const params = new URLSearchParams({ limit: '50' })
  if (before !== null) params.set('before', String(before))
  if (convProfile.value) params.set('profile', convProfile.value)
  if (convScope.value) params.set('scope', convScope.value)
  if (convAppliedKeyword.value) params.set('keyword', convAppliedKeyword.value)
  if (convAppliedAccount.value) params.set('account', convAppliedAccount.value)
  if (convAppliedSince.value) params.set('since', convAppliedSince.value)
  if (convAppliedUntil.value) params.set('until', convAppliedUntil.value)
  return `/api/conversations?${params.toString()}`
}

function applyConversationPage(data: ConversationsResponse, append: boolean) {
  convData.value = data
  convProfiles.value = Array.isArray(data.profiles) ? data.profiles : []
  const items = Array.isArray(data.items) ? data.items : []
  convError.value = ''
  if (data.available === false) {
    if (!append) {
      convItems.value = []
      convExtended.value = false
    }
    convNextBefore.value = null
    return
  }
  if (append) {
    convItems.value = mergeConversationItems(convItems.value, items)
    convExtended.value = true
  } else {
    convItems.value = items
    convExtended.value = false
  }
  convNextBefore.value = data.next_before ? String(data.next_before) : null
}

function applyConversationRefresh(data: ConversationsResponse) {
  convData.value = data
  convProfiles.value = Array.isArray(data.profiles) ? data.profiles : []
  convError.value = ''
  const items = Array.isArray(data.items) ? data.items : []
  if (data.available === false) {
    convItems.value = []
    convExtended.value = false
    convNextBefore.value = null
    return
  }
  if (convExtended.value) {
    convItems.value = mergeConversationItems(convItems.value, items)
  } else {
    convItems.value = items
    convNextBefore.value = data.next_before ? String(data.next_before) : null
  }
}

async function resetConversations() {
  if (disposed || document.hidden || tab.value !== 'conversations') return
  convSeq += 1
  const seq = convSeq
  convPoll?.abort()
  convPoll = null
  convReset?.abort()
  const controller = new AbortController()
  convReset = controller
  convLoading.value = true
  convLoadingMore.value = false
  try {
    const data = await api.get<ConversationsResponse>(conversationPath(null), controller.signal)
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    applyConversationPage(data, false)
  } catch (exc) {
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    convError.value = errorText(exc, '沟通日志加载失败')
  } finally {
    if (convReset === controller) convReset = null
    if (seq === convSeq) convLoading.value = false
  }
}

async function loadOlder() {
  if (disposed || document.hidden || tab.value !== 'conversations') return
  if (convLoading.value || convLoadingMore.value || convNextBefore.value === null) return
  const seq = convSeq
  const before = convNextBefore.value
  const controller = new AbortController()
  convReset?.abort()
  convReset = controller
  convLoadingMore.value = true
  try {
    const data = await api.get<ConversationsResponse>(conversationPath(before), controller.signal)
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    applyConversationPage(data, true)
  } catch (exc) {
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    convError.value = errorText(exc, '加载更早的沟通记录失败')
  } finally {
    if (convReset === controller) convReset = null
    if (seq === convSeq) convLoadingMore.value = false
  }
}

async function refreshConversations() {
  if (disposed || document.hidden || tab.value !== 'conversations') return
  if (convLoading.value || convLoadingMore.value || convPoll) return
  const seq = convSeq
  const controller = new AbortController()
  convPoll = controller
  try {
    const data = await api.get<ConversationsResponse>(conversationPath(null), controller.signal)
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    applyConversationRefresh(data)
  } catch (exc) {
    if (disposed || controller.signal.aborted || seq !== convSeq) return
    convError.value = errorText(exc, '沟通日志刷新失败')
  } finally {
    if (convPoll === controller) convPoll = null
  }
}

function stopConversationPoll() {
  if (conversationTimer !== undefined) {
    window.clearInterval(conversationTimer)
    conversationTimer = undefined
  }
}

function stopConversation() {
  stopConversationPoll()
  convReset?.abort()
  convReset = null
  convPoll?.abort()
  convPoll = null
  convLoading.value = false
  convLoadingMore.value = false
}

function startConversationPoll() {
  stopConversationPoll()
  if (disposed || document.hidden || tab.value !== 'conversations') return
  conversationTimer = window.setInterval(() => {
    if (!document.hidden && tab.value === 'conversations') void refreshConversations()
  }, CONVERSATION_POLL_MS)
}

function startConversations() {
  if (disposed || document.hidden || tab.value !== 'conversations') return
  if (convData.value) void refreshConversations()
  else void resetConversations()
  startConversationPoll()
}

function changeScope(value: string) {
  if (value === convScope.value) return
  convScope.value = value
  void resetConversations()
}

function changeProfile(value: string) {
  if (value === convProfile.value) return
  convProfile.value = value
  void resetConversations()
}

function submitConversationFilters() {
  convAppliedKeyword.value = convKeyword.value.trim()
  convAppliedAccount.value = convAccount.value.trim()
  convAppliedSince.value = convSince.value
  convAppliedUntil.value = convUntil.value
  void resetConversations()
}

function clearConversationFilters() {
  convKeyword.value = ''
  convAccount.value = ''
  convSince.value = ''
  convUntil.value = ''
  convAppliedKeyword.value = ''
  convAppliedAccount.value = ''
  convAppliedSince.value = ''
  convAppliedUntil.value = ''
  void resetConversations()
}

function stopUpdate() {
  updateSeq += 1
  updateAbort?.abort()
  updateAbort = null
  updateLoading.value = false
}

async function loadUpdate() {
  if (disposed || document.hidden || tab.value !== 'update') return
  const seq = ++updateSeq
  updateAbort?.abort()
  const controller = new AbortController()
  updateAbort = controller
  updateLoading.value = true
  try {
    const data = await api.get<UpdateResponse>('/api/update', controller.signal)
    if (disposed || controller.signal.aborted || seq !== updateSeq) return
    try {
      const versionData = await api.get<VersionResponse>('/api/version', controller.signal)
      if (disposed || controller.signal.aborted || seq !== updateSeq) return
      if (versionData.manifest) data.manifest = versionData.manifest
      if (versionData.agreement) data.agreement = versionData.agreement
    } catch {
      // 版本握手失败不应遮蔽更新状态；manifest 仍可能由 /api/update 提供。
    }
    updateData.value = data
    updateError.value = ''
  } catch (exc) {
    if (disposed || controller.signal.aborted || seq !== updateSeq) return
    updateError.value = errorText(exc, '更新状态暂不可用')
  } finally {
    if (updateAbort === controller) {
      updateAbort = null
      updateLoading.value = false
    }
  }
}

async function checkUpdate() {
  if (updateChecking.value || disposed) return
  updateSeq += 1
  const seq = updateSeq
  updateAbort?.abort()
  updateAbort = null
  updateChecking.value = true
  try {
    const data = await api.post<UpdateResponse>('/api/update', { action: 'check' })
    if (disposed || seq !== updateSeq) return
    updateData.value = data
    updateError.value = ''
    toast.push('更新检查完成', 'success')
  } catch (exc) {
    if (disposed || seq !== updateSeq) return
    updateError.value = errorText(exc, '检查更新失败')
    toast.push(updateError.value, 'error')
  } finally {
    updateChecking.value = false
  }
}

async function applyUpdate() {
  if (updateApplying.value || disposed) return
  if (updateData.value?.restart_available !== true) {
    toast.push('当前环境不支持自动重启，无法在面板内应用更新', 'error')
    return
  }
  const confirmed = await ask({
    title: '应用更新',
    message:
      '将停止机器人、备份数据并快进到远端最新提交；依赖安装、迁移或启动失败会自动回滚。确定继续？',
    confirmText: '应用更新',
    cancelText: '取消',
    danger: true,
  })
  if (!confirmed || disposed) return
  updateApplying.value = true
  updateError.value = ''
  try {
    const data = await api.post<UpdateResponse>('/api/update', { action: 'apply' })
    updateData.value = data
    const status = text(data.status)
    if (status === 'succeeded') {
      toast.push('更新完成，机器人已重启', 'success')
    } else if (status === 'up_to_date') {
      toast.push('已经是最新版本，无需更新', 'info')
    } else {
      toast.push(`更新流程已返回：${status || '未知状态'}`, 'info')
    }
    await loadUpdate()
  } catch (exc) {
    const message =
      exc instanceof Error && exc.message ? exc.message : '应用更新失败'
    updateError.value = message
    toast.push(message, 'error')
    await loadUpdate()
  } finally {
    updateApplying.value = false
  }
}

function selectTab(next: TabKey) {
  if (next === tab.value) return
  tab.value = next
  if (next === 'runtime') void startRuntime()
  else stopRuntime()
  if (next === 'conversations') startConversations()
  else stopConversation()
  if (next === 'update') void loadUpdate()
  else stopUpdate()
}

function onVisibilityChange() {
  if (document.hidden) {
    stopRuntime()
    stopConversation()
    stopUpdate()
    return
  }
  if (tab.value === 'runtime') void startRuntime()
  else if (tab.value === 'conversations') startConversations()
  else void loadUpdate()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void startRuntime()
})

onBeforeUnmount(() => {
  disposed = true
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopRuntime()
  stopConversation()
  stopUpdate()
})
</script>

<template>
  <div class="logs-page">
    <div class="tabs" role="tablist" aria-label="日志与更新视图">
      <button
        v-for="item in TABS"
        :id="`logs-tab-${item.key}`"
        :key="item.key"
        type="button"
        class="tab"
        role="tab"
        :aria-selected="tab === item.key"
        :aria-controls="`logs-panel-${item.key}`"
        :data-test="`logs-tab-${item.key}`"
        @click="selectTab(item.key)"
      >
        {{ item.label }}
      </button>
    </div>

    <div
      v-if="tab === 'runtime'"
      id="logs-panel-runtime"
      class="tab-panel"
      role="tabpanel"
      aria-labelledby="logs-tab-runtime"
    >
      <SectionCard
        title="运行日志"
        description="只读查看白名单内的 Bot 日志；实时通道不可用时自动回退为轮询。"
        icon="≡"
        data-test="logs-runtime"
      >
        <template #actions>
          <div class="runtime-head">
            <span class="live-indicator" :data-state="liveState" data-test="logs-live">
              <StatusDot :tone="liveTone" />
              <span>{{ liveLabel }}</span>
            </span>
            <AppButton size="sm" :disabled="logLoading" @click="refreshRuntime">
              {{ logLoading ? '读取中…' : '刷新' }}
            </AppButton>
          </div>
        </template>

        <div class="log-controls">
          <div class="field">
            <span>日志来源</span>
            <Listbox
              :model-value="logName"
              :options="sourceOptions"
              label="日志来源"
              @update:model-value="changeSource"
            />
          </div>
          <div class="field">
            <span>读取行数</span>
            <Listbox
              :model-value="String(logTail)"
              :options="TAIL_OPTIONS"
              label="读取行数"
              @update:model-value="changeTail"
            />
          </div>
          <label class="field">
            <span>过滤当前日志</span>
            <input v-model="logKeyword" type="search" placeholder="输入关键字过滤日志行" />
          </label>
        </div>

        <div v-if="logData" class="log-meta">
          <span>{{ logData.label || logData.name }}</span>
          <span v-if="logData.path">路径 <code>{{ logData.path }}</code></span>
          <span v-if="logData.modified">更新于 {{ logData.modified }}</span>
          <span>大小 {{ formatBytes(logData.size) }}</span>
        </div>

        <div class="form-actions log-actions">
          <AppButton size="sm" :disabled="!visibleLines.length" @click="copyLog">复制</AppButton>
          <AppButton size="sm" :disabled="!visibleLines.length" @click="downloadLog">下载</AppButton>
          <span class="text-hint">显示 {{ visibleLines.length }} / {{ logLines.length }} 行</span>
        </div>

        <div v-if="logError" class="notice error runtime-notice" role="alert">
          <span>运行日志加载失败：{{ logError }}</span>
          <AppButton size="sm" @click="refreshRuntime">重试</AppButton>
        </div>
        <div v-if="liveState === 'polling'" class="notice runtime-notice">
          实时通道不可用，已回退为每 2 秒轮询。
        </div>

        <div v-if="logLoading && !logData" class="notice">正在读取运行日志…</div>
        <div
          v-else-if="logData && !logData.available"
          class="notice"
          data-test="logs-unavailable"
        >
          日志文件当前不可用，可能尚未生成或已被轮转。
          <template v-if="logData.path">路径：{{ logData.path }}。</template>
        </div>
        <template v-else-if="logData">
          <div v-if="logData.truncated" class="notice" data-test="logs-truncated">
            文件较大，仅显示末尾 {{ logLines.length }} 行。
          </div>
          <ul v-if="visibleLines.length" class="log-lines list-reset" data-test="log-lines">
            <li
              v-for="(line, index) in visibleLines"
              :key="index"
              class="log-line"
              data-test="log-line"
            >
              {{ line }}
            </li>
          </ul>
          <div v-else class="empty">
            {{ logLines.length ? '没有匹配当前过滤条件的日志行。' : '日志文件为空。' }}
          </div>
        </template>
      </SectionCard>
    </div>

    <div
      v-else-if="tab === 'conversations'"
      id="logs-panel-conversations"
      class="tab-panel"
      role="tabpanel"
      aria-labelledby="logs-tab-conversations"
    >
      <SectionCard
        title="沟通日志"
        description="只读查询 Bot 记录的消息与回复；支持账号、时间、范围、人格和关键词筛选。"
        icon="◈"
        data-test="logs-conversations"
      >
        <template #actions>
          <AppButton size="sm" :disabled="convLoading" @click="resetConversations">
            {{ convLoading ? '读取中…' : '刷新' }}
          </AppButton>
        </template>

        <form class="conversation-controls" @submit.prevent="submitConversationFilters">
          <div class="field">
            <span>会话范围</span>
            <Listbox
              :model-value="convScope"
              :options="scopeOptions"
              label="会话范围"
              @update:model-value="changeScope"
            />
          </div>
          <div class="field">
            <span>人格</span>
            <Listbox
              :model-value="convProfile"
              :options="profileOptions"
              label="人格筛选"
              @update:model-value="changeProfile"
            />
          </div>
          <label class="field">
            <span>Bot 账号</span>
            <input
              v-model="convAccount"
              type="text"
              inputmode="numeric"
              placeholder="按账号筛选"
              data-test="conv-account"
            />
          </label>
          <label class="field">
            <span>起始时间</span>
            <input v-model="convSince" type="datetime-local" data-test="conv-since" />
          </label>
          <label class="field">
            <span>结束时间</span>
            <input v-model="convUntil" type="datetime-local" data-test="conv-until" />
          </label>
          <label class="field">
            <span>关键词</span>
            <input
              v-model="convKeyword"
              type="search"
              placeholder="搜索消息或回复"
              data-test="conv-keyword"
            />
          </label>
          <div class="field conversation-actions">
            <AppButton type="submit" size="sm" :disabled="convLoading">查询</AppButton>
            <AppButton
              size="sm"
              :disabled="convLoading"
              data-test="conv-clear"
              @click="clearConversationFilters"
            >
              清除筛选
            </AppButton>
          </div>
        </form>

        <div class="conversation-toolbar">
          <span class="text-hint">{{ convSummary }}</span>
          <AppButton
            v-if="convNextBefore !== null"
            size="sm"
            :disabled="convLoadingMore"
            @click="loadOlder"
          >
            {{ convLoadingMore ? '加载中…' : '加载更早' }}
          </AppButton>
        </div>

        <div v-if="convError" class="notice error runtime-notice" role="alert">
          <span>沟通日志加载失败：{{ convError }}</span>
          <AppButton size="sm" @click="resetConversations">重试</AppButton>
        </div>
        <div v-if="!convData && !convError" class="notice">正在读取沟通日志…</div>
        <div
          v-else-if="convData && convData.available === false"
          class="notice"
          data-test="conversations-unavailable"
        >
          {{ conversationReason(convData.reason) }}
        </div>
        <template v-else-if="convData">
          <div
            v-if="convAccountNotice"
            class="notice"
            data-test="conversation-account-notice"
          >
            {{ convAccountNotice }}
          </div>
          <div
            v-if="convAttributionNotice"
            class="notice"
            data-test="conversation-attribution-notice"
          >
            {{ convAttributionNotice }}
          </div>
          <ul
            v-if="convItems.length"
            class="conversation-list list-reset"
            data-test="conversation-list"
          >
            <li
              v-for="item in convItems"
              :key="item.id"
              class="conversation-row"
              data-test="conversation-row"
            >
              <div class="conversation-meta">
                <span class="pill">{{ scopeLabel(item.scope) }}</span>
                <time class="conversation-time">{{ item.time || '时间未知' }}</time>
                <span v-if="item.profile" class="conversation-tag">人格 {{ item.profile }}</span>
                <span class="conversation-tag">{{ conversationTarget(item) }}</span>
              </div>
              <p class="conversation-message">{{ item.message || '（空消息）' }}</p>
              <p v-if="item.respond" class="conversation-reply">回复：{{ item.respond }}</p>
            </li>
          </ul>
          <div v-else class="empty">
            {{ convLoading ? '正在读取沟通记录…' : '没有匹配的沟通记录。' }}
          </div>
        </template>
      </SectionCard>
    </div>

    <div
      v-else
      id="logs-panel-update"
      class="tab-panel"
      role="tabpanel"
      aria-labelledby="logs-tab-update"
    >
      <SectionCard
        title="更新状态"
        description="版本握手、远端差异与持久化阶段事件；应用更新会停服、备份并在失败时自动回滚。"
        icon="↥"
        data-test="logs-update"
      >
        <template #actions>
          <div class="runtime-head">
            <AppButton
              v-if="canApplyUpdate"
              size="sm"
              :disabled="updateApplying || updateChecking || updateLoading"
              data-test="update-apply"
              @click="applyUpdate"
            >
              {{ updateApplying ? '应用中…' : '应用更新' }}
            </AppButton>
            <AppButton size="sm" :disabled="updateChecking || updateLoading || updateApplying" @click="checkUpdate">
              {{ updateChecking ? '检查中…' : '检查更新' }}
            </AppButton>
          </div>
        </template>

        <div v-if="updateError" class="notice error runtime-notice" role="alert">
          <span>更新检查失败：{{ updateError }}</span>
          <AppButton size="sm" :disabled="updateLoading" @click="loadUpdate">重新读取</AppButton>
        </div>
        <div v-if="!updateData && !updateError" class="notice">正在读取更新状态…</div>

        <template v-if="updateData">
          <div class="update-summary">
            <div class="update-fact" data-test="update-version">
              <span>面板版本</span>
              <strong>{{ text(updateData.version) || '暂不可用' }}</strong>
            </div>
            <div class="update-fact">
              <span>分支</span>
              <strong>{{ text(updateData.branch) || '暂不可用' }}</strong>
            </div>
            <div class="update-fact">
              <span>当前提交</span>
              <strong>{{ text(updateData.short) || text(updateData.head) || '暂不可用' }}</strong>
            </div>
            <div class="update-fact">
              <span>远端差异</span>
              <strong data-test="update-diff">{{ updateDiffText }}</strong>
            </div>
          </div>

          <div
            v-if="updateData.available === false"
            class="notice"
            data-test="update-unavailable"
          >
            {{ updateReason(updateData.reason) }}
          </div>
          <template v-else>
            <div class="update-meta">
              <span>上游：{{ text(updateData.upstream) || '未配置' }}</span>
              <span>工作区：{{ updateDirtyText }}</span>
            </div>
            <div v-if="updateData.dirty" class="notice">
              工作区存在未提交的改动，自动更新会被拒绝。
            </div>
          </template>

          <div v-if="updateData.supervisor" class="update-block" data-test="update-supervisor">
            <h3>更新监督器</h3>
            <p class="text-hint">
              状态：{{ text(updateData.supervisor.status) || '未知' }}
              <span v-if="updateData.supervisor.failed_phase">
                · 失败阶段：{{ updateData.supervisor.failed_phase }}
              </span>
              <span v-if="updateData.supervisor.rolled_back"> · 已回滚</span>
            </p>
            <div v-if="updateData.supervisor.error" class="notice error" role="alert">
              {{ text(updateData.supervisor.error.message) || text(updateData.supervisor.error.code) }}
            </div>
            <p class="text-hint">
              应用更新与重启已接入 v2 接口；缺少重启能力时按钮会隐藏，仍可前往
              <a href="/legacy#monitor">旧版更新操作</a>。失败状态会持久化在此。
            </p>
          </div>

          <div class="update-block">
            <h3>远端提交</h3>
            <ul v-if="updateCommits.length" class="update-list list-reset">
              <li v-for="commit in updateCommits" :key="commit">{{ commit }}</li>
            </ul>
            <p v-else class="text-hint">{{ updateCommitsHint }}</p>
          </div>

          <div class="update-block">
            <h3>变更文件</h3>
            <ul v-if="updateChanged.length" class="update-list changed list-reset">
              <li v-for="file in updateChanged" :key="file">{{ file }}</li>
            </ul>
            <p v-else class="text-hint">{{ updateChangedHint }}</p>
          </div>

          <div v-if="updateManifest" class="update-block" data-test="update-manifest">
            <h3>更新包 manifest</h3>
            <template v-if="updateManifest.available">
              <div class="update-meta">
                <span>目标版本：{{ text(updateManifest.version) || '未知' }}</span>
                <span v-if="updateManifest.commit">提交：{{ shortHash(updateManifest.commit) }}</span>
                <span v-if="updateManifest.built_at">构建：{{ updateManifest.built_at }}</span>
              </div>
            </template>
            <p v-else class="text-hint">
              manifest 不可用（{{ text(updateManifest.reason) || 'MANIFEST_MISSING' }}），
              版本握手不会判定为通过。
            </p>
            <template v-if="updateAgreement">
              <p class="text-hint" data-test="update-agreement">
                版本核对：
                <span v-for="(value, name) in updateAgreementChecks" :key="name">
                  {{ name }}={{ agreementText(value) }} ·
                </span>
                结果：{{ updateAgreement.ok ? '一致' : '未通过' }}
              </p>
              <p
                v-if="updateAgreement.mismatched?.length || updateAgreement.missing?.length"
                class="text-hint"
              >
                <span v-if="updateAgreement.mismatched?.length">
                  不一致：{{ updateAgreement.mismatched.join('、') }}
                </span>
                <span v-if="updateAgreement.missing?.length">
                  无法确认：{{ updateAgreement.missing.join('、') }}
                </span>
              </p>
            </template>
          </div>

          <div class="update-block" data-test="update-hashes">
            <h3>受控文件哈希</h3>
            <div class="update-meta">
              <span>
                requirements.lock：
                <code>{{ shortHash(updateData.requirements_sha256) || '不可用' }}</code>
              </span>
              <span>
                迁移脚本：
                <code>{{ shortHash(updateData.migration_sha256) || '不可用' }}</code>
              </span>
            </div>
          </div>

          <div
            v-if="updateEvents.length"
            class="update-block"
            data-test="update-events"
          >
            <h3>阶段事件</h3>
            <ul class="update-list events list-reset">
              <li
                v-for="(event, index) in updateEvents"
                :key="`${event.at}-${event.stage}-${index}`"
                :data-ok="event.ok"
              >
                <StatusDot :tone="eventTone(event)" />
                <span>{{ eventLabel(event) }}</span>
                <span v-if="event.rolled_back" class="text-hint">· 已回滚</span>
                <time v-if="event.at" class="text-hint">{{ event.at }}</time>
              </li>
            </ul>
          </div>

          <div v-if="updateData.requirements_changed" class="notice">
            依赖锁文件有变化，应用更新前请确认依赖安装流程。
          </div>
          <div v-if="updateData.migration_changed" class="notice">
            数据库迁移脚本有变化，应用更新前请确认迁移流程。
          </div>
        </template>

        <p class="text-hint update-note">
          更新状态与阶段事件会持久化；没有自动重启能力时只能在部署流程里应用更新。
        </p>
      </SectionCard>
    </div>
  </div>
</template>

<style scoped>
.logs-page {
  display: grid;
  gap: var(--gap-card);
  min-width: 0;
}

.tab-panel {
  min-width: 0;
}

.logs-page .notice {
  overflow-wrap: anywhere;
}

.runtime-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.live-indicator {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-6);
  font-size: var(--fs-12);
  white-space: nowrap;
}

.log-controls {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 0.8fr) minmax(0, 1.4fr);
  gap: var(--gap-grid);
  align-items: end;
}

.log-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin: 12px 0 0;
  color: var(--text-7);
  font-size: var(--fs-12);
}

.log-meta code {
  font-size: var(--fs-11);
  overflow-wrap: anywhere;
}

.log-actions {
  margin-top: 10px;
}

.runtime-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
}

.log-lines {
  margin-top: 12px;
  max-height: 58vh;
  overflow: auto;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-3);
  display: grid;
  gap: 2px;
  font-family: var(--font-mono);
  font-size: var(--fs-12);
  line-height: 1.5;
}

.log-line {
  min-width: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.conversation-controls {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: var(--gap-grid);
  align-items: end;
}

.conversation-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: end;
}

.conversation-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 14px;
}

.conversation-list {
  display: grid;
  gap: 0;
  margin-top: 4px;
}

.conversation-row {
  min-width: 0;
  padding: 12px 0;
  border-bottom: 1px solid var(--line-faint);
}

.conversation-row:last-child {
  border-bottom: 0;
}

.conversation-meta {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
  color: var(--text-8);
  font-size: var(--fs-11);
}

.conversation-time {
  white-space: nowrap;
}

.conversation-tag {
  overflow-wrap: anywhere;
}

.conversation-message {
  margin: 8px 0 0;
  font-size: var(--fs-13);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.conversation-reply {
  margin: 6px 0 0;
  padding-left: 10px;
  border-left: 2px solid var(--line-mid);
  color: var(--text-6);
  font-size: var(--fs-12);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.update-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.update-fact {
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.update-fact span {
  display: block;
  color: var(--text-7);
  font-size: var(--fs-12);
}

.update-fact strong {
  display: block;
  margin-top: 4px;
  font-size: var(--fs-14);
  overflow-wrap: anywhere;
}

.update-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 12px;
  color: var(--text-7);
  font-size: var(--fs-12);
}

.update-block {
  min-width: 0;
  margin-top: 18px;
}

.update-block h3 {
  margin: 0 0 8px;
  font-size: var(--fs-14);
}

.update-list {
  display: grid;
  gap: 6px;
}

.update-list li {
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
  font-family: var(--font-mono);
  font-size: var(--fs-11);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.update-list.changed li {
  font-family: inherit;
  font-size: var(--fs-12);
}

.update-list.events li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-family: inherit;
  font-size: var(--fs-12);
}

.update-list.events li[data-ok='false'] {
  border-color: var(--danger, var(--line-mid));
}

.update-note {
  margin: 18px 0 0;
}

@media (max-width: 1024px) {
  .log-controls {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }

  .conversation-controls {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
}

@media (max-width: 800px) {
  .log-controls,
  .conversation-controls {
    grid-template-columns: 1fr;
  }

  .conversation-actions {
    justify-content: flex-start;
  }
}
</style>
