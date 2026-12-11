<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../api/useApi'
import AppButton from '../components/ui/AppButton.vue'
import AppField from '../components/ui/AppField.vue'
import AppSwitch from '../components/ui/AppSwitch.vue'
import Drawer from '../components/ui/Drawer.vue'
import Listbox from '../components/ui/Listbox.vue'
import SectionCard from '../components/ui/SectionCard.vue'
import StatusDot from '../components/ui/StatusDot.vue'
import type { ListboxOption } from '../components/ui/types'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'

type Tone = 'good' | 'warn' | 'bad' | 'unknown'
type TaskStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled'

type AssistantAttachment = {
  name: string
  kind: string
  url: string
}

type AssistantTask = {
  id: string | number
  status: string
  tool: string
  prompt: string
  created_at?: unknown
  updated_at?: unknown
  result?: unknown
  error?: unknown
  attachments: AssistantAttachment[]
}

type AssistantEvent = {
  id: string | number | null
  stage: string
  tool: string
  ok: boolean | null
  error?: unknown
  detail?: unknown
  duration: number | null
  at?: unknown
}

type TaskListResponse = { tasks?: unknown; counts?: unknown }
type TaskDetailResponse = { task?: unknown; events?: unknown }
type SubmitResponse = { task?: unknown }

type WarmupConfig = {
  enabled: boolean
  groups: string[]
  private: boolean
  quiet_start: string
  quiet_end: string
  daily_cap: number
  probability: number
}

const STATUS_META: Record<TaskStatus, { label: string; tone: Tone }> = {
  queued: { label: '排队中', tone: 'warn' },
  running: { label: '执行中', tone: 'warn' },
  done: { label: '已完成', tone: 'good' },
  failed: { label: '失败', tone: 'bad' },
  cancelled: { label: '已取消', tone: 'unknown' },
}
const STATUS_KEYS = Object.keys(STATUS_META) as TaskStatus[]

const TOOL_OPTIONS: ListboxOption[] = [
  {
    value: 'status',
    label: '运行状态',
    description: '采集服务器 CPU、内存、磁盘与进程快照',
  },
]
const TOOL_LABELS: Record<string, string> = { status: '运行状态' }

const STAGE_LABELS: Record<string, string> = {
  queued: '排队',
  running: '执行中',
  done: '完成',
  finished: '完成',
  failed: '失败',
  cancelled: '已取消',
  submit: '已提交',
  validate: '校验',
}

const POLL_INTERVAL = 2000
const LIST_LIMIT = 50

const WARMUP_DEFAULTS: WarmupConfig = {
  enabled: false,
  groups: [],
  private: false,
  quiet_start: '23:00',
  quiet_end: '08:00',
  daily_cap: 30,
  probability: 0,
}
const WARMUP_GROUP_LIMIT = 100
const GROUP_ID_PATTERN = /^\d{1,20}$/
const QUIET_TIME_PATTERN = /^(?:[01]\d|2[0-3]):[0-5]\d$/

const api = useApi()
const { ask } = useConfirm()
const toast = useToast()

const tool = ref('status')
const prompt = ref('')
const submitting = ref(false)
const submitError = ref('')

const tasks = ref<AssistantTask[]>([])
const counts = ref<Record<string, number>>({})
const listError = ref('')
const listLoading = ref(false)
const listLoaded = ref(false)

const warmupEnabled = ref(WARMUP_DEFAULTS.enabled)
const warmupPrivate = ref(WARMUP_DEFAULTS.private)
const warmupGroupsText = ref('')
const warmupQuietStart = ref(WARMUP_DEFAULTS.quiet_start)
const warmupQuietEnd = ref(WARMUP_DEFAULTS.quiet_end)
const warmupCap = ref<number | string>(WARMUP_DEFAULTS.daily_cap)
const warmupProbability = ref<number | string>(WARMUP_DEFAULTS.probability)
const warmupLoading = ref(false)
const warmupLoaded = ref(false)
const warmupSaving = ref(false)
const warmupAttempted = ref(false)
const warmupError = ref('')

const drawerOpen = ref(false)
const selectedId = ref<string | number | null>(null)
const detailTask = ref<AssistantTask | null>(null)
const detailEvents = ref<AssistantEvent[]>([])
const detailLoading = ref(false)
const detailError = ref('')
const cancelError = ref('')
const cancelling = ref(false)

let disposed = false
let listBusy = false
let listAbort: AbortController | null = null
let detailAbort: AbortController | null = null
let pollTimer: number | undefined

const statusCounts = computed(() =>
  STATUS_KEYS.map((key) => {
    const raw = counts.value[key]
    const value =
      typeof raw === 'number' && Number.isFinite(raw)
        ? raw
        : tasks.value.filter((task) => statusKey(task.status) === key).length
    return { key, label: STATUS_META[key].label, value }
  }),
)
const hasCounts = computed(() => statusCounts.value.some((item) => item.value > 0))

const warmupGroups = computed(() => parseGroupIds(warmupGroupsText.value))
const warmupGroupsError = computed(() => {
  for (const id of warmupGroups.value) {
    if (!GROUP_ID_PATTERN.test(id)) return '群号须为 1–20 位数字'
    if (!/[1-9]/.test(id)) return '群号不能全为 0'
  }
  if (warmupGroups.value.length > WARMUP_GROUP_LIMIT) {
    return `群号最多 ${WARMUP_GROUP_LIMIT} 个`
  }
  return ''
})
const warmupQuietStartError = computed(() =>
  QUIET_TIME_PATTERN.test(warmupQuietStart.value.trim()) ? '' : '静默开始须为 HH:MM',
)
const warmupQuietEndError = computed(() =>
  QUIET_TIME_PATTERN.test(warmupQuietEnd.value.trim()) ? '' : '静默结束须为 HH:MM',
)
const warmupCapError = computed(() => {
  const value = numeric(warmupCap.value)
  if (value === null || !Number.isInteger(value)) return '每日上限须为整数'
  if (value < 1 || value > 500) return '每日上限须在 1 到 500 之间'
  return ''
})
const warmupProbabilityError = computed(() => {
  const value = numeric(warmupProbability.value)
  if (value === null) return '概率须为数字'
  if (value < 0 || value > 1) return '概率须在 0 到 1 之间'
  return ''
})

const canCancel = computed(() => {
  const key = statusKey(detailTask.value?.status)
  return key === 'queued' || key === 'running'
})
const drawerTitle = computed(() =>
  detailTask.value ? `任务 #${detailTask.value.id}` : '任务详情',
)
const detailResult = computed(() => displayText(detailTask.value?.result))
const detailTaskError = computed(() => displayText(detailTask.value?.error))
const detailAttachments = computed(() => detailTask.value?.attachments ?? [])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function numeric(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return null
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function displayText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value, null, 2) ?? ''
  } catch {
    return String(value)
  }
}

function formatTime(value: unknown): string {
  if (value === null || value === undefined || value === '') return '时间未知'
  let date: Date
  if (typeof value === 'number' && Number.isFinite(value)) {
    date = new Date(value > 1e12 ? value : value * 1000)
  } else if (typeof value === 'string') {
    const raw = value.trim()
    if (!raw) return '时间未知'
    if (/^\d+(?:\.\d+)?$/.test(raw)) {
      const seconds = Number(raw)
      date = new Date(seconds > 1e12 ? seconds : seconds * 1000)
    } else {
      date = new Date(raw)
    }
  } else {
    return '时间未知'
  }
  if (Number.isNaN(date.getTime())) {
    return typeof value === 'string' ? value : '时间未知'
  }
  return date.toLocaleString('zh-CN', { hour12: false })
}

function durationText(value: unknown): string {
  const number = numeric(value)
  if (number === null || number < 0) return ''
  return `${Math.round(number * 1000) / 1000} 秒`
}

function statusKey(status: unknown): string {
  return typeof status === 'string' ? status.trim().toLowerCase() : ''
}

function statusMeta(status: unknown): { key: string; label: string; tone: Tone } {
  const key = statusKey(status)
  const meta = STATUS_META[key as TaskStatus]
  if (meta) return { key, ...meta }
  return { key: key || 'unknown', label: key || '未知', tone: 'unknown' }
}

function toolLabel(value: unknown): string {
  const key = text(value)
  if (!key) return '未知工具'
  return TOOL_LABELS[key] ?? key
}

function stageLabel(value: unknown): string {
  const key = text(value)
  if (!key) return '事件'
  return STAGE_LABELS[key.toLowerCase()] ?? key
}

function eventTone(ok: boolean | null): Tone {
  if (ok === true) return 'good'
  if (ok === false) return 'bad'
  return 'unknown'
}

function okLabel(ok: boolean | null): string {
  if (ok === true) return '成功'
  if (ok === false) return '失败'
  return '未知'
}

function numericRecord(value: unknown): Record<string, number> {
  if (!isRecord(value)) return {}
  const record: Record<string, number> = {}
  for (const [key, raw] of Object.entries(value)) {
    const number = numeric(raw)
    if (number !== null) record[key] = number
  }
  return record
}

function safeAttachmentUrl(value: unknown): string {
  const url = text(value)
  if (!url || url.length > 2000 || /[\u0000-\u0020\\]/.test(url)) return ''
  if (url.startsWith('/api/')) return url
  if (!/^https?:\/\//i.test(url)) return ''
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? url : ''
  } catch {
    return ''
  }
}

function normalizeAttachments(value: unknown): AssistantAttachment[] {
  if (!Array.isArray(value)) return []
  const attachments: AssistantAttachment[] = []
  for (const item of value) {
    if (!isRecord(item)) continue
    const name = text(item.name)
    const kind = text(item.kind)
    const url = safeAttachmentUrl(item.url)
    if (!name || name.length > 120) continue
    if (!kind || kind.length > 32) continue
    if (!url) continue
    attachments.push({ name, kind, url })
  }
  return attachments
}

function normalizeTask(value: unknown): AssistantTask | null {
  if (!isRecord(value)) return null
  const id = value.id
  if (typeof id !== 'string' && typeof id !== 'number') return null
  return {
    id,
    status: typeof value.status === 'string' ? value.status : '',
    tool: typeof value.tool === 'string' ? value.tool : '',
    prompt: typeof value.prompt === 'string' ? value.prompt : '',
    created_at: value.created_at,
    updated_at: value.updated_at,
    result: value.result,
    error: value.error,
    attachments: normalizeAttachments(value.attachments),
  }
}

function normalizeEvent(value: unknown): AssistantEvent | null {
  if (!isRecord(value)) return null
  let ok: boolean | null = null
  if (typeof value.ok === 'boolean') ok = value.ok
  else if (value.ok === 1) ok = true
  else if (value.ok === 0) ok = false
  return {
    id: typeof value.id === 'string' || typeof value.id === 'number' ? value.id : null,
    stage: typeof value.stage === 'string' ? value.stage : '',
    tool: typeof value.tool === 'string' ? value.tool : '',
    ok,
    error: value.error,
    detail: value.detail,
    duration: numeric(value.duration),
    at: value.at,
  }
}

function applyTaskList(data: TaskListResponse | null | undefined) {
  const rawTasks = data && Array.isArray(data.tasks) ? data.tasks : []
  tasks.value = rawTasks
    .map(normalizeTask)
    .filter((task): task is AssistantTask => task !== null)
  counts.value = numericRecord(data?.counts)
}

function upsertTask(task: AssistantTask) {
  const id = String(task.id)
  const index = tasks.value.findIndex((item) => String(item.id) === id)
  if (index >= 0) tasks.value.splice(index, 1, task)
  else tasks.value.unshift(task)
}

function parseGroupIds(raw: string): string[] {
  const groups: string[] = []
  for (const part of raw.split(/[\s,，;；]+/)) {
    const id = part.trim()
    if (id && !groups.includes(id)) groups.push(id)
  }
  return groups
}

function warmupConfigFrom(value: unknown): WarmupConfig {
  if (!isRecord(value)) return { ...WARMUP_DEFAULTS, groups: [] }
  const groups: string[] = []
  if (Array.isArray(value.groups)) {
    for (const raw of value.groups) {
      if (typeof raw !== 'string' || !GROUP_ID_PATTERN.test(raw) || !/[1-9]/.test(raw)) continue
      if (!groups.includes(raw)) groups.push(raw)
    }
  }
  const cap = numeric(value.daily_cap)
  const probability = numeric(value.probability)
  return {
    enabled: value.enabled === true,
    groups: groups.slice(0, WARMUP_GROUP_LIMIT),
    private: value.private === true,
    quiet_start:
      typeof value.quiet_start === 'string' && QUIET_TIME_PATTERN.test(value.quiet_start)
        ? value.quiet_start
        : WARMUP_DEFAULTS.quiet_start,
    quiet_end:
      typeof value.quiet_end === 'string' && QUIET_TIME_PATTERN.test(value.quiet_end)
        ? value.quiet_end
        : WARMUP_DEFAULTS.quiet_end,
    daily_cap:
      cap !== null && Number.isInteger(cap) && cap >= 1 && cap <= 500
        ? cap
        : WARMUP_DEFAULTS.daily_cap,
    probability:
      probability !== null && probability >= 0 && probability <= 1
        ? probability
        : WARMUP_DEFAULTS.probability,
  }
}

function applyWarmup(config: WarmupConfig) {
  warmupEnabled.value = config.enabled
  warmupPrivate.value = config.private
  warmupGroupsText.value = config.groups.join(', ')
  warmupQuietStart.value = config.quiet_start
  warmupQuietEnd.value = config.quiet_end
  warmupCap.value = config.daily_cap
  warmupProbability.value = config.probability
  warmupAttempted.value = false
}

async function loadWarmup() {
  if (disposed || warmupLoading.value) return
  warmupLoading.value = true
  warmupError.value = ''
  try {
    const data = await api.get<unknown>('/api/assistant/warmup')
    if (disposed) return
    applyWarmup(warmupConfigFrom(data))
    warmupLoaded.value = true
  } catch (exc) {
    if (disposed) return
    warmupError.value = `暖场配置加载失败：${errorText(exc, '请稍后重试')}`
  } finally {
    if (!disposed) warmupLoading.value = false
  }
}

function buildWarmupConfig(): WarmupConfig | null {
  warmupAttempted.value = true
  const cap = numeric(warmupCap.value)
  const probability = numeric(warmupProbability.value)
  if (
    warmupGroupsError.value ||
    warmupQuietStartError.value ||
    warmupQuietEndError.value ||
    warmupCapError.value ||
    warmupProbabilityError.value ||
    cap === null ||
    probability === null
  ) {
    return null
  }
  return {
    enabled: warmupEnabled.value,
    groups: [...warmupGroups.value],
    private: warmupPrivate.value,
    quiet_start: warmupQuietStart.value.trim(),
    quiet_end: warmupQuietEnd.value.trim(),
    daily_cap: cap,
    probability,
  }
}

async function saveWarmup() {
  if (warmupSaving.value || disposed) return
  const config = buildWarmupConfig()
  if (!config) {
    warmupError.value = '请检查暖场配置中的错误后再保存'
    return
  }
  warmupSaving.value = true
  warmupError.value = ''
  try {
    const data = await api.post<unknown>('/api/assistant/warmup', config)
    if (disposed) return
    applyWarmup(warmupConfigFrom(data))
    warmupLoaded.value = true
    toast.push('暖场配置已保存', 'success')
  } catch (exc) {
    if (disposed) return
    warmupError.value = `暖场配置保存失败：${errorText(exc, '请稍后重试')}`
    toast.push(warmupError.value, 'error')
  } finally {
    if (!disposed) warmupSaving.value = false
  }
}

async function loadTasks(options: { force?: boolean; silent?: boolean } = {}) {
  if (disposed) return
  if (listBusy && !options.force) return
  if (options.force) listAbort?.abort()
  const controller = new AbortController()
  listAbort = controller
  listBusy = true
  if (!options.silent) listLoading.value = true
  try {
    const data = await api.get<TaskListResponse>(
      `/api/assistant/tasks?limit=${LIST_LIMIT}`,
      controller.signal,
    )
    if (disposed || controller.signal.aborted) return
    applyTaskList(data)
    listError.value = ''
    listLoaded.value = true
  } catch (exc) {
    if (disposed || controller.signal.aborted) return
    listError.value = errorText(exc, '任务队列加载失败')
    listLoaded.value = true
  } finally {
    if (listAbort === controller) {
      listAbort = null
      listBusy = false
      listLoading.value = false
    }
  }
}

async function loadDetail(id: string | number) {
  if (disposed) return
  detailAbort?.abort()
  const controller = new AbortController()
  detailAbort = controller
  detailLoading.value = true
  detailError.value = ''
  cancelError.value = ''
  try {
    const data = await api.get<TaskDetailResponse>(
      `/api/assistant/tasks/${encodeURIComponent(String(id))}`,
      controller.signal,
    )
    if (disposed || controller.signal.aborted) return
    if (selectedId.value === null || String(selectedId.value) !== String(id)) return
    const task = normalizeTask(data?.task)
    if (task) detailTask.value = task
    detailEvents.value =
      data && Array.isArray(data.events)
        ? data.events
            .map(normalizeEvent)
            .filter((event): event is AssistantEvent => event !== null)
        : []
  } catch (exc) {
    if (disposed || controller.signal.aborted) return
    if (selectedId.value === null || String(selectedId.value) !== String(id)) return
    detailError.value = errorText(exc, '任务详情加载失败')
  } finally {
    if (detailAbort === controller) {
      detailAbort = null
      detailLoading.value = false
    }
  }
}

function refreshTasks() {
  void loadTasks({ force: true })
}

function retryDetail() {
  if (selectedId.value !== null) void loadDetail(selectedId.value)
}

function openTask(task: AssistantTask) {
  selectedId.value = task.id
  detailTask.value = { ...task }
  detailEvents.value = []
  detailError.value = ''
  cancelError.value = ''
  drawerOpen.value = true
  void loadDetail(task.id)
}

function closeDrawer() {
  drawerOpen.value = false
  selectedId.value = null
  detailAbort?.abort()
  detailAbort = null
  detailLoading.value = false
  detailError.value = ''
  cancelError.value = ''
  detailEvents.value = []
  detailTask.value = null
}

async function submitTask() {
  if (submitting.value || disposed) return
  const toolValue = tool.value
  if (!toolValue) return
  submitting.value = true
  submitError.value = ''
  try {
    const data = await api.post<SubmitResponse>('/api/assistant/tasks', {
      tool: toolValue,
      args: {},
      prompt: prompt.value.trim(),
    })
    if (disposed) return
    const task = normalizeTask(data?.task)
    if (task) upsertTask(task)
    prompt.value = ''
    toast.push('任务已提交', 'success')
  } catch (exc) {
    if (disposed) return
    submitError.value = errorText(exc, '任务提交失败')
    toast.push(submitError.value, 'error')
  } finally {
    submitting.value = false
  }
}

async function cancelSelected() {
  const task = detailTask.value
  if (!task || !canCancel.value || cancelling.value) return
  const id = task.id
  const confirmed = await ask({
    title: '取消任务',
    message: `确认取消任务 #${id}？任务会标记为已取消，正在执行的一步可能仍会完成。`,
    confirmText: '确认取消',
    cancelText: '保留任务',
    danger: true,
  })
  if (!confirmed || disposed) return
  cancelling.value = true
  cancelError.value = ''
  try {
    const data = await api.post<{ task?: unknown }>(
      `/api/assistant/tasks/${encodeURIComponent(String(id))}/cancel`,
    )
    if (disposed) return
    const cancelled = normalizeTask(data?.task)
    if (cancelled && selectedId.value !== null && String(selectedId.value) === String(id)) {
      detailTask.value = cancelled
    }
    toast.push('取消请求已提交', 'success')
    if (selectedId.value !== null && String(selectedId.value) === String(id)) {
      await Promise.all([loadDetail(id), loadTasks({ force: true, silent: true })])
    } else {
      void loadTasks({ force: true, silent: true })
    }
  } catch (exc) {
    if (disposed) return
    cancelError.value = errorText(exc, '取消任务失败')
    toast.push(cancelError.value, 'error')
  } finally {
    cancelling.value = false
  }
}

function stopPolling() {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function startPolling() {
  stopPolling()
  if (disposed || document.hidden) return
  pollTimer = window.setInterval(() => {
    if (disposed || document.hidden) return
    void loadTasks({ silent: true })
  }, POLL_INTERVAL)
}

function onVisibilityChange() {
  if (document.hidden) {
    stopPolling()
    return
  }
  void loadTasks({ force: true, silent: true })
  startPolling()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void Promise.all([loadTasks(), loadWarmup()])
  startPolling()
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  document.removeEventListener('visibilitychange', onVisibilityChange)
  listAbort?.abort()
  listAbort = null
  listBusy = false
  detailAbort?.abort()
  detailAbort = null
  detailLoading.value = false
})
</script>

<template>
  <div class="assistant-page" data-test="assistant-page">
    <SectionCard
      title="任务输入"
      description="提交助手任务；当前开放运行状态查询，提示词可留空。"
      icon="✳"
      data-test="assistant-composer"
    >
      <form class="assistant-form" @submit.prevent="submitTask">
        <div class="field">
          <span>工具</span>
          <Listbox
            v-model="tool"
            :options="TOOL_OPTIONS"
            label="助手工具"
            :disabled="submitting"
          />
        </div>
        <label class="field prompt-field">
          <span>提示词（可选）</span>
          <textarea
            v-model="prompt"
            rows="3"
            maxlength="8000"
            placeholder="补充任务备注，例如：晚间巡检"
            :disabled="submitting"
            data-test="assistant-prompt"
          />
        </label>
        <div class="form-actions assistant-actions">
          <AppButton
            type="submit"
            variant="primary"
            :disabled="submitting"
            data-test="assistant-submit"
          >
            {{ submitting ? '提交中…' : '提交任务' }}
          </AppButton>
          <span class="text-hint">提交后进入队列，状态每 2 秒刷新。</span>
        </div>
      </form>
      <div
        v-if="submitError"
        class="notice error assistant-notice"
        role="alert"
        data-test="assistant-submit-error"
      >
        提交失败：{{ submitError }}
      </div>
    </SectionCard>

    <SectionCard
      title="任务队列"
      description="最近的助手任务；选择任务查看执行轨迹与结果。"
      icon="≡"
      data-test="assistant-queue"
    >
      <template #actions>
        <AppButton
          size="sm"
          :disabled="listLoading"
          data-test="assistant-refresh"
          @click="refreshTasks"
        >
          {{ listLoading ? '刷新中…' : '刷新' }}
        </AppButton>
      </template>

      <div v-if="hasCounts" class="assistant-counts" data-test="assistant-counts">
        <span
          v-for="item in statusCounts"
          :key="item.key"
          class="pill count-pill"
          :data-status="item.key"
          :data-test="`assistant-count-${item.key}`"
        >
          {{ item.label }} {{ item.value }}
        </span>
      </div>

      <div
        v-if="listError"
        class="notice error assistant-notice"
        role="alert"
        data-test="assistant-list-error"
      >
        <span>任务队列加载失败：{{ listError }}</span>
        <AppButton size="sm" data-test="assistant-list-retry" @click="refreshTasks">
          重试
        </AppButton>
      </div>

      <div v-if="!listLoaded && listLoading" class="notice">正在读取任务队列…</div>

      <ul v-if="tasks.length" class="task-list list-reset" data-test="assistant-list">
        <li v-for="task in tasks" :key="String(task.id)">
          <button
            type="button"
            class="task-row"
            data-test="assistant-task-row"
            :data-task-id="String(task.id)"
            @click="openTask(task)"
          >
            <span class="task-top">
              <span
                class="pill task-status"
                :data-status="statusMeta(task.status).key"
                data-test="assistant-task-status"
              >
                <StatusDot :tone="statusMeta(task.status).tone" />
                {{ statusMeta(task.status).label }}
              </span>
              <span class="task-tool" data-test="assistant-task-tool">
                {{ toolLabel(task.tool) }}
              </span>
              <time class="task-time" data-test="assistant-task-created">
                {{ formatTime(task.created_at) }}
              </time>
            </span>
            <span class="task-prompt" data-test="assistant-task-prompt">
              {{ task.prompt || '（无提示词）' }}
            </span>
          </button>
        </li>
      </ul>

      <div v-else-if="listLoaded && !listError" class="empty" data-test="assistant-empty">
        队列为空，提交一个任务开始。
      </div>
    </SectionCard>

    <SectionCard
      title="暖场配置"
      description="默认关闭；目标群号须显式列出，私聊仅发送给超级用户；静默时段内不发送；每日上限按成功发送次数计算；概率为调度器每次尝试命中的概率。"
      icon="☀"
      data-test="assistant-warmup"
    >
      <div
        v-if="warmupLoading && !warmupLoaded"
        class="notice"
        data-test="assistant-warmup-loading"
      >
        正在读取暖场配置…
      </div>
      <form class="warmup-form" novalidate @submit.prevent="saveWarmup">
        <div class="warmup-switches">
          <AppSwitch
            v-model="warmupEnabled"
            label="启用暖场"
            data-test="assistant-warmup-enabled"
          />
          <AppSwitch
            v-model="warmupPrivate"
            label="私聊发送给超级用户"
            data-test="assistant-warmup-private"
          />
        </div>
        <div class="warmup-grid">
          <AppField
            class="warmup-groups"
            id="assistant-warmup-groups"
            label="目标群号"
            hint="多个群号用逗号、分号或空白分隔，最多 100 个；留空表示不向群发送。"
            :error="warmupAttempted ? warmupGroupsError : ''"
          >
            <textarea
              id="assistant-warmup-groups"
              v-model="warmupGroupsText"
              rows="3"
              placeholder="例如：123456789, 987654321"
              data-test="assistant-warmup-groups"
            />
          </AppField>
          <AppField
            id="assistant-warmup-quiet-start"
            label="静默开始"
            hint="HH:MM，静默时段内不发送。"
            :error="warmupAttempted ? warmupQuietStartError : ''"
          >
            <input
              id="assistant-warmup-quiet-start"
              v-model="warmupQuietStart"
              type="time"
              data-test="assistant-warmup-quiet-start"
            />
          </AppField>
          <AppField
            id="assistant-warmup-quiet-end"
            label="静默结束"
            hint="HH:MM，静默时段内不发送。"
            :error="warmupAttempted ? warmupQuietEndError : ''"
          >
            <input
              id="assistant-warmup-quiet-end"
              v-model="warmupQuietEnd"
              type="time"
              data-test="assistant-warmup-quiet-end"
            />
          </AppField>
          <AppField
            id="assistant-warmup-cap"
            label="每日上限"
            hint="按成功发送次数计算，1–500。"
            :error="warmupAttempted ? warmupCapError : ''"
          >
            <input
              id="assistant-warmup-cap"
              v-model.number="warmupCap"
              type="number"
              min="1"
              max="500"
              step="1"
              data-test="assistant-warmup-cap"
            />
          </AppField>
          <AppField
            id="assistant-warmup-probability"
            label="发送概率"
            hint="每次调度尝试命中的概率，0–1。"
            :error="warmupAttempted ? warmupProbabilityError : ''"
          >
            <input
              id="assistant-warmup-probability"
              v-model.number="warmupProbability"
              type="number"
              min="0"
              max="1"
              step="0.05"
              data-test="assistant-warmup-probability"
            />
          </AppField>
        </div>
        <div class="form-actions warmup-actions">
          <AppButton
            type="submit"
            variant="primary"
            :disabled="warmupSaving || warmupLoading || !warmupLoaded"
            data-test="assistant-warmup-save"
          >
            {{ warmupSaving ? '保存中…' : '保存配置' }}
          </AppButton>
          <span class="text-hint">保存后按新配置调度。</span>
        </div>
      </form>
      <div
        v-if="warmupError"
        class="notice error assistant-notice"
        role="alert"
        data-test="assistant-warmup-error"
      >
        <span>{{ warmupError }}</span>
        <AppButton
          v-if="!warmupLoaded"
          size="sm"
          :disabled="warmupLoading"
          data-test="assistant-warmup-retry"
          @click="loadWarmup"
        >
          重试
        </AppButton>
      </div>
    </SectionCard>

    <Drawer :open="drawerOpen" :title="drawerTitle" @close="closeDrawer">
      <div class="assistant-detail" data-test="assistant-detail">
        <div class="detail-top">
          <span
            v-if="detailTask"
            class="pill task-status"
            :data-status="statusMeta(detailTask.status).key"
            data-test="assistant-detail-status"
          >
            <StatusDot :tone="statusMeta(detailTask.status).tone" />
            {{ statusMeta(detailTask.status).label }}
          </span>
          <AppButton size="sm" data-test="assistant-detail-close" @click="closeDrawer">
            关闭
          </AppButton>
        </div>

        <div
          v-if="detailError"
          class="notice error assistant-notice"
          role="alert"
          data-test="assistant-detail-error"
        >
          <span>任务详情加载失败：{{ detailError }}</span>
          <AppButton
            v-if="selectedId !== null"
            size="sm"
            data-test="assistant-detail-retry"
            @click="retryDetail"
          >
            重试
          </AppButton>
        </div>

        <div v-if="detailLoading" class="notice">正在读取任务详情…</div>

        <template v-if="detailTask">
          <dl class="detail-facts">
            <div>
              <dt>任务</dt>
              <dd>#{{ detailTask.id }}</dd>
            </div>
            <div>
              <dt>工具</dt>
              <dd>{{ toolLabel(detailTask.tool) }}</dd>
            </div>
            <div>
              <dt>创建时间</dt>
              <dd>{{ formatTime(detailTask.created_at) }}</dd>
            </div>
            <div>
              <dt>更新时间</dt>
              <dd>{{ formatTime(detailTask.updated_at) }}</dd>
            </div>
          </dl>

          <div class="detail-block">
            <h3>提示词</h3>
            <p class="detail-text" data-test="assistant-detail-prompt">
              {{ detailTask.prompt || '（无提示词）' }}
            </p>
          </div>

          <div
            v-if="detailTaskError"
            class="notice error assistant-notice"
            role="alert"
            data-test="assistant-task-error"
          >
            任务失败：{{ detailTaskError }}
          </div>

          <div v-if="detailResult" class="detail-block" data-test="assistant-result">
            <h3>结果</h3>
            <pre class="detail-result">{{ detailResult }}</pre>
          </div>

          <div
            v-if="detailAttachments.length"
            class="detail-block"
            data-test="assistant-attachments"
          >
            <h3>附件</h3>
            <ul class="attachment-list list-reset">
              <li
                v-for="(item, index) in detailAttachments"
                :key="`${item.url}-${index}`"
                class="attachment-row"
                data-test="assistant-attachment"
              >
                <a
                  class="attachment-link"
                  :href="item.url"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ item.name }}
                </a>
                <span class="pill attachment-kind">{{ item.kind }}</span>
              </li>
            </ul>
          </div>

          <div class="detail-actions">
            <AppButton
              v-if="canCancel"
              variant="danger"
              :disabled="cancelling"
              data-test="assistant-cancel"
              @click="cancelSelected"
            >
              {{ cancelling ? '取消中…' : '取消任务' }}
            </AppButton>
          </div>

          <div
            v-if="cancelError"
            class="notice error assistant-notice"
            role="alert"
            data-test="assistant-cancel-error"
          >
            取消失败：{{ cancelError }}
          </div>

          <div class="detail-block">
            <h3>执行轨迹</h3>
            <ol
              v-if="detailEvents.length"
              class="event-list list-reset"
              data-test="assistant-events"
            >
              <li
                v-for="(event, index) in detailEvents"
                :key="`${event.id ?? 'event'}-${index}`"
                class="event-row"
                data-test="assistant-event"
              >
                <div class="event-head">
                  <StatusDot :tone="eventTone(event.ok)" />
                  <strong class="event-stage" data-test="assistant-event-stage">
                    {{ stageLabel(event.stage) }}
                  </strong>
                  <span class="pill event-tool">{{ toolLabel(event.tool) }}</span>
                  <span
                    class="event-ok"
                    :class="{ good: event.ok === true, bad: event.ok === false }"
                    data-test="assistant-event-ok"
                  >
                    {{ okLabel(event.ok) }}
                  </span>
                  <span
                    v-if="durationText(event.duration)"
                    class="event-duration"
                    data-test="assistant-event-duration"
                  >
                    {{ durationText(event.duration) }}
                  </span>
                </div>
                <p v-if="displayText(event.detail)" class="event-detail">
                  {{ displayText(event.detail) }}
                </p>
                <p
                  v-if="displayText(event.error)"
                  class="event-error"
                  data-test="assistant-event-error"
                >
                  错误：{{ displayText(event.error) }}
                </p>
                <time class="event-time">{{ formatTime(event.at) }}</time>
              </li>
            </ol>
            <div v-else-if="!detailLoading && !detailError" class="empty">暂无执行事件。</div>
          </div>
        </template>
      </div>
    </Drawer>
  </div>
</template>

<style scoped>
.assistant-page {
  display: grid;
  gap: var(--gap-card);
  min-width: 0;
}

.assistant-page > .card + .card {
  margin-top: 0;
}

.assistant-form {
  display: grid;
  grid-template-columns: minmax(0, 220px) minmax(0, 1fr);
  gap: var(--gap-grid);
  align-items: start;
}

.assistant-actions {
  grid-column: 1 / -1;
  margin-top: 0;
}

.assistant-page .notice {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.assistant-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
}

.warmup-form {
  display: grid;
  gap: var(--gap-grid);
}

.warmup-switches {
  display: flex;
  align-items: center;
  gap: 4px 24px;
  flex-wrap: wrap;
}

.warmup-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--gap-grid);
}

.warmup-groups {
  grid-column: 1 / -1;
}

.warmup-actions {
  margin-top: 0;
}

.assistant-counts {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.count-pill {
  font-variant-numeric: tabular-nums;
}

.task-list {
  display: grid;
  gap: 8px;
  margin-top: 4px;
}

.task-row {
  display: grid;
  gap: 6px;
  width: 100%;
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-3);
  color: var(--ink);
  text-align: left;
}

.task-row:hover {
  border-color: var(--line-mid);
  background: var(--surface-2);
}

.task-row:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.task-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.task-status[data-status='done'] {
  border-color: var(--line-soft);
  color: var(--success);
}

.task-status[data-status='failed'] {
  border-color: var(--danger-border);
  background: var(--danger-bg);
  color: var(--danger);
}

.task-tool {
  min-width: 0;
  color: var(--text-6);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.task-time {
  margin-left: auto;
  color: var(--text-9);
  font-size: var(--fs-11);
  white-space: nowrap;
}

.task-prompt {
  display: -webkit-box;
  overflow: hidden;
  min-width: 0;
  color: var(--text-5);
  font-size: var(--fs-13);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.assistant-detail {
  display: grid;
  gap: 14px;
  min-width: 0;
}

.detail-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.detail-facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 8px;
  margin: 0;
}

.detail-facts > div {
  min-width: 0;
  padding: 9px 11px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.detail-facts dt {
  color: var(--text-8);
  font-size: var(--fs-11);
}

.detail-facts dd {
  margin: 2px 0 0;
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.detail-block {
  min-width: 0;
}

.detail-block h3 {
  margin: 0 0 6px;
  font-size: var(--fs-14);
}

.detail-text {
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
  font-size: var(--fs-13);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.detail-result {
  max-height: 240px;
  overflow: auto;
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
  font-family: var(--font-mono);
  font-size: var(--fs-11);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.detail-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.attachment-list {
  display: grid;
  gap: 6px;
}

.attachment-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.attachment-link {
  color: var(--accent);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.attachment-kind {
  padding: 2px 8px;
  font-size: var(--fs-11);
}

.event-list {
  display: grid;
  gap: 8px;
}

.event-row {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.event-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.event-stage {
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.event-tool {
  padding: 2px 8px;
  font-size: var(--fs-11);
}

.event-ok {
  color: var(--text-8);
  font-size: var(--fs-11);
}

.event-ok.good {
  color: var(--success);
}

.event-ok.bad {
  color: var(--danger);
}

.event-duration {
  margin-left: auto;
  color: var(--text-8);
  font-size: var(--fs-11);
  white-space: nowrap;
}

.event-detail {
  margin: 6px 0 0;
  color: var(--text-6);
  font-size: var(--fs-12);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.event-error {
  margin: 4px 0 0;
  color: var(--danger);
  font-size: var(--fs-12);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.event-time {
  display: block;
  margin-top: 4px;
  color: var(--text-9);
  font-size: var(--fs-11);
}

@media (max-width: 800px) {
  .assistant-form {
    grid-template-columns: 1fr;
  }

  .assistant-actions {
    grid-column: auto;
  }

  .warmup-grid {
    grid-template-columns: 1fr;
  }

  .task-time {
    margin-left: 0;
  }
}
</style>
