<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import AppButton from '../../components/ui/AppButton.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import StatusDot from '../../components/ui/StatusDot.vue'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'

type Tone = 'good' | 'warn' | 'bad' | 'unknown'

type ServiceInfo = {
  state?: string | null
  connected?: boolean | null
  injected?: boolean | null
  reason?: string | null
  detail?: string | null
  base?: string | null
  pid?: number | null
}

type RestartInfo = {
  running?: boolean | null
  error?: string | null
  available?: boolean | null
}

type CacheInfo = {
  files?: number | null
  bytes?: number | null
  oldest?: string | null
  newest?: string | null
}

type BotStatusResponse = {
  bot?: ServiceInfo | null
  snowluma?: ServiceInfo | null
  rag?: ServiceInfo | null
  restart?: RestartInfo | null
  cache?: CacheInfo | null
}

type LiveCpu = {
  percent?: number | null
  cores?: number | null
  threads?: number | null
  temp?: number | null
  brand?: string | null
}

type LiveMemory = {
  percent?: number | null
  used?: number | null
  total?: number | null
}

type LiveDisk = {
  percent?: number | null
  mount?: string | null
  path?: string | null
  used?: number | null
  total?: number | null
  error?: string | null
}

type LiveInfo = {
  cpu?: LiveCpu | null
  memory?: LiveMemory | null
  disks?: LiveDisk[] | null
  load?: string | null
  uptime?: number | null
}

type SystemInfo = {
  hostname?: string | null
  os?: string | null
  arch?: string | null
  python_version?: string | null
  pid?: number | null
  boot_time?: number | null
}

type StatusEvent = {
  id?: number | null
  ts?: number | null
  at?: number | null
  time?: number | null
  kind?: string | null
  title?: string | null
  message?: string | null
  detail?: string | null
  resolved_ts?: number | null
}

type StatusOverviewResponse = {
  enabled?: boolean | null
  live?: LiveInfo | null
  system?: SystemInfo | null
  events?: StatusEvent[] | null
  host?: string | null
  counts?: Record<string, unknown> | null
}

type AlertExplainLog = {
  name?: string | null
  label?: string | null
  href?: string | null
}

type AlertExplainEvent = {
  id?: number | null
  ts?: number | null
  kind?: string | null
  title?: string | null
  detail?: string | null
  resolved?: boolean | null
  resolved_ts?: number | null
}

type AlertExplainResponse = {
  generated_at?: string | null
  model?: string | null
  window_hours?: number | null
  bullets?: string[] | null
  suggestions?: string[] | null
  log?: AlertExplainLog | null
  events?: AlertExplainEvent[] | null
  total_events?: number | null
  truncated?: boolean | null
  fallback?: boolean | null
  error?: string | null
  note?: string | null
  cached?: boolean | null
  stale?: boolean | null
  generated?: boolean | null
  empty?: boolean | null
  store_available?: boolean | null
}

type ServiceView = {
  key: string
  label: string
  tone: Tone
  value: string
  detail: string
}

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const botStatus = ref<BotStatusResponse | null>(null)
const botError = ref('')
const botLoading = ref(false)
const overview = ref<StatusOverviewResponse | null>(null)
const overviewError = ref('')
const overviewLoading = ref(false)
const alertExplain = ref<AlertExplainResponse | null>(null)
const alertExplainError = ref('')
const alertExplainLoading = ref(false)
const restartBusy = ref(false)

let timer: number | undefined
let disposed = false

const STATE_LABELS: Record<string, string> = {
  ready: '运行中',
  online: '在线',
  running: '运行中',
  healthy: '正常',
  starting: '启动中',
  restarting: '重启中',
  loading: '加载中',
  degraded: '降级运行',
  offline: '离线',
  stopped: '已停止',
  failed: '失败',
  error: '异常',
  unknown: '状态未知',
}

const SNOWLUMA_REASONS: Record<string, string> = {
  ok: '注入与连接状态已确认',
  inferred: '未配置 Bot QQ 号，按进程推断注入状态',
  'no-password': '未配置 WebUI 密码，只能确认 WebUI 在线',
  'login-failed': 'WebUI 登录失败，检查 WebUI 密码文件',
  unreachable: 'WebUI 无法连接',
  unexpected: 'WebUI 返回了无法识别的数据',
}

const EVENT_KINDS: Record<string, string> = {
  alert: '告警',
  error: '异常',
  fail: '失败',
  resolved: '恢复',
  restart: '重启',
  report: '报告',
  resource: '资源',
  network: '网络',
  llm: '模型',
  status: '状态',
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string' && item.trim() !== '')
}

function numeric(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function optionalBoolean(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function stateText(state: unknown): string {
  const key = text(state).toLowerCase()
  return STATE_LABELS[key] ?? (key || '暂不可用')
}

function stateTone(state: unknown): Tone {
  const key = text(state).toLowerCase()
  if (['ready', 'online', 'running', 'healthy', 'ok'].includes(key)) return 'good'
  if (['starting', 'restarting', 'loading', 'degraded'].includes(key)) return 'warn'
  if (['offline', 'stopped', 'failed', 'error'].includes(key)) return 'bad'
  return 'unknown'
}

function percentText(value: unknown): string {
  const number = numeric(value)
  if (number === null) return '暂不可用'
  return `${Math.round(number * 10) / 10}%`
}

function barWidth(value: unknown): string {
  const number = numeric(value)
  return `${Math.min(100, Math.max(0, number ?? 0))}%`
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

function formatDuration(value: unknown): string {
  const seconds = numeric(value)
  if (seconds === null) return '暂不可用'
  const total = Math.max(0, Math.floor(seconds))
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  if (days > 0) return `${days} 天 ${hours} 小时`
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  return `${minutes} 分`
}

function formatTime(value: unknown): string {
  let date: Date
  if (typeof value === 'number' && Number.isFinite(value)) {
    if (value <= 0) return '暂不可用'
    date = new Date(value > 1e12 ? value : value * 1000)
  } else if (typeof value === 'string' && value.trim()) {
    date = new Date(value)
  } else {
    return '暂不可用'
  }
  if (Number.isNaN(date.getTime())) return '暂不可用'
  return date.toLocaleString('zh-CN', { hour12: false })
}

function snowlumaReason(reason: unknown): string {
  return SNOWLUMA_REASONS[text(reason).toLowerCase()] ?? ''
}

function cacheView(cache: CacheInfo | null | undefined): { tone: Tone; value: string; detail: string } {
  if (!cache) return { tone: 'unknown', value: '暂不可用', detail: '解析器缓存数据未返回' }
  const files = numeric(cache.files)
  if (files === null) return { tone: 'unknown', value: '暂不可用', detail: '缓存文件数未返回' }
  if (files <= 0) return { tone: 'unknown', value: '暂无缓存文件', detail: '尚未写入解析器缓存' }
  const oldest = text(cache.oldest)
  const newest = text(cache.newest)
  const parts = [`占用 ${formatBytes(cache.bytes)}`]
  if (oldest) parts.push(`最旧 ${oldest}`)
  if (newest) parts.push(`最新 ${newest}`)
  return { tone: 'good', value: `${files} 个文件`, detail: parts.join(' · ') }
}

const services = computed<ServiceView[]>(() => {
  const data = botStatus.value
  if (!data) return []
  const bot = data.bot
  const qqConnected = optionalBoolean(bot?.connected)
  const snowluma = data.snowluma
  const snowInjected = optionalBoolean(snowluma?.injected)
  const snowConnected = optionalBoolean(snowluma?.connected)
  const rag = data.rag
  const botPid = numeric(bot?.pid)
  const snowTone: Tone = !snowluma
    ? 'unknown'
    : stateTone(snowluma.state) === 'bad'
      ? 'bad'
      : snowInjected === false
        ? 'warn'
        : snowInjected === true && snowConnected === false
          ? 'warn'
          : snowInjected === true && snowConnected === true
            ? 'good'
            : stateTone(snowluma.state)
  const snowDetail = snowluma
    ? text(snowluma.detail) ||
      snowlumaReason(snowluma.reason) ||
      (text(snowluma.base) ? `地址 ${text(snowluma.base)}` : '')
    : 'SnowLuma 状态未返回'
  return [
    {
      key: 'bot',
      label: 'Bot 进程',
      tone: stateTone(bot?.state),
      value: stateText(bot?.state),
      detail: botPid === null ? '' : `进程 PID ${botPid}`,
    },
    {
      key: 'qq',
      label: 'QQ 连接',
      tone: qqConnected === true ? 'good' : qqConnected === false ? 'bad' : 'unknown',
      value: qqConnected === true ? '已连接' : qqConnected === false ? '未连接' : '暂不可用',
      detail: !bot ? 'Bot 状态未返回' : qqConnected === null ? '连接状态未返回' : '',
    },
    {
      key: 'snowluma',
      label: 'SnowLuma',
      tone: snowTone,
      value: !snowluma
        ? '暂不可用'
        : `${stateText(snowluma.state)}${
            snowInjected === false ? ' · 未注入' : snowInjected === true ? ' · 已注入' : ' · 注入状态未知'
          }`,
      detail: snowDetail,
    },
    {
      key: 'rag',
      label: 'RAG 服务',
      tone: stateTone(rag?.state),
      value: rag ? stateText(rag.state) : '暂不可用',
      detail: rag ? '' : 'RAG 状态未返回',
    },
    {
      key: 'cache',
      label: '解析器缓存',
      ...cacheView(data.cache),
    },
  ]
})

const restart = computed<RestartInfo | null>(() => botStatus.value?.restart ?? null)
const restartRunning = computed(() => restart.value?.running === true)
const restartTone = computed<Tone>(() => {
  if (restartBusy.value || restartRunning.value) return 'warn'
  if (text(restart.value?.error)) return 'bad'
  if (restart.value?.available === false) return 'unknown'
  if (restart.value?.available === true) return 'good'
  return 'unknown'
})
const restartText = computed(() => {
  if (restartBusy.value) return '正在提交重启请求'
  if (restartRunning.value) return '重启进行中，等待 Bot 重新上线'
  if (text(restart.value?.error)) return '上次重启失败'
  if (restart.value?.available === false) return '当前环境不支持自动重启'
  if (restart.value?.available === true) return '可重启'
  return '重启状态暂不可用'
})
const restartDisabled = computed(() => {
  return restartBusy.value || restartRunning.value || restart.value?.available === false
})
const restartButtonLabel = computed(() => {
  if (restartBusy.value) return '提交中…'
  if (restartRunning.value) return '重启中…'
  return '重启 Bot'
})

const live = computed<LiveInfo | null>(() => overview.value?.live ?? null)
const system = computed<SystemInfo | null>(() => overview.value?.system ?? null)
const disks = computed<LiveDisk[]>(() => {
  const value = live.value?.disks
  return Array.isArray(value)
    ? value.filter((disk): disk is LiveDisk => typeof disk === 'object' && disk !== null)
    : []
})
const events = computed<StatusEvent[]>(() => {
  const value = overview.value?.events
  return Array.isArray(value)
    ? value.filter((event): event is StatusEvent => typeof event === 'object' && event !== null)
    : []
})
const alertExplainGenerated = computed(() => alertExplain.value?.generated === true)
const alertExplainFallback = computed(() => alertExplain.value?.fallback === true)
const alertExplainBullets = computed<string[]>(() => stringList(alertExplain.value?.bullets))
const alertExplainSuggestions = computed<string[]>(() => stringList(alertExplain.value?.suggestions))
const alertExplainEvents = computed<AlertExplainEvent[]>(() => {
  const value = alertExplain.value?.events
  return Array.isArray(value)
    ? value.filter((event): event is AlertExplainEvent => typeof event === 'object' && event !== null)
    : []
})
const alertExplainLogHref = computed(() => {
  const href = text(alertExplain.value?.log?.href)
  return href.startsWith('#/logs') ? href : '#/logs'
})
const alertExplainLogLabel = computed(() => text(alertExplain.value?.log?.label) || '运行日志')
const alertExplainLogName = computed(() => text(alertExplain.value?.log?.name))
const alertExplainShowRaw = computed(
  () => alertExplainBullets.value.length === 0 && alertExplainEvents.value.length > 0,
)
const alertExplainMeta = computed(() => {
  const data = alertExplain.value
  if (!data) return ''
  const windowHours = numeric(data.window_hours)
  const parts = [`最近 ${windowHours === null ? 24 : windowHours} 小时`]
  if (alertExplainGenerated.value) {
    const generatedAt = text(data.generated_at)
    parts.push(generatedAt ? `生成于 ${formatTime(generatedAt)}` : '生成时间未知')
    const model = text(data.model)
    if (model) parts.push(`模型 ${model}`)
  }
  if (data.cached) parts.push(data.stale ? '缓存结果（已过期）' : '缓存结果')
  return parts.join(' · ')
})
const systemHost = computed(() => text(system.value?.hostname) || text(overview.value?.host))
const hasLive = computed(() => {
  const data = live.value
  if (!data) return false
  return Boolean(
    data.cpu ||
      data.memory ||
      (Array.isArray(data.disks) && data.disks.length > 0) ||
      text(data.load) ||
      numeric(data.uptime) !== null,
  )
})
const cpuDetail = computed(() => {
  const cpu = live.value?.cpu
  if (!cpu) return ''
  const parts: string[] = []
  const cores = numeric(cpu.cores)
  const threads = numeric(cpu.threads)
  if (cores !== null) parts.push(`${cores} 核`)
  if (threads !== null) parts.push(`${threads} 线程`)
  const brand = text(cpu.brand)
  if (brand) parts.push(brand)
  return parts.join(' · ')
})
const memoryDetail = computed(() => {
  const memory = live.value?.memory
  if (!memory) return ''
  const used = numeric(memory.used)
  const total = numeric(memory.total)
  if (used === null || total === null) return ''
  return `已用 ${formatBytes(used)} / ${formatBytes(total)}`
})
const temperatureText = computed(() => {
  const temp = numeric(live.value?.cpu?.temp)
  return temp === null ? '暂不可用' : `${Math.round(temp * 10) / 10}°C`
})

function diskName(disk: LiveDisk, index: number): string {
  return text(disk.mount) || text(disk.path) || `磁盘 ${index + 1}`
}

function diskDetail(disk: LiveDisk): string {
  const error = text(disk.error)
  if (error) return `读取失败：${error}`
  const used = numeric(disk.used)
  const total = numeric(disk.total)
  if (used === null || total === null) return numeric(disk.percent) === null ? '使用率暂不可用' : ''
  return `${formatBytes(used)} / ${formatBytes(total)}`
}

function eventTimestamp(event: StatusEvent): number | null {
  return numeric(event.ts) ?? numeric(event.at) ?? numeric(event.time)
}

function eventTitle(event: StatusEvent): string {
  return text(event.title) || text(event.message) || '未命名事件'
}

function eventTime(event: StatusEvent): string {
  return formatTime(eventTimestamp(event))
}

function eventKind(event: StatusEvent): string {
  const kind = text(event.kind).toLowerCase()
  return EVENT_KINDS[kind] ?? kind
}

function eventTone(event: StatusEvent): Tone {
  const kind = text(event.kind).toLowerCase()
  if (['resolved', 'recover', 'recovered', 'success', 'ok'].includes(kind)) return 'good'
  if (['alert', 'warn', 'warning', 'degraded'].includes(kind)) return 'warn'
  if (['error', 'fail', 'failed', 'offline', 'down'].includes(kind)) return 'bad'
  return 'unknown'
}

function eventResolved(event: StatusEvent): boolean {
  const resolved = numeric(event.resolved_ts)
  return resolved !== null && resolved > 0
}

function systemValue(value: unknown, fallback = '暂不可用'): string {
  const result = text(value)
  return result || fallback
}

async function loadBot() {
  if (botLoading.value || disposed) return
  botLoading.value = true
  try {
    const data = await api.get<BotStatusResponse>('/api/bot-status')
    if (disposed) return
    botStatus.value = data
    botError.value = ''
  } catch (exc) {
    if (disposed) return
    botError.value = exc instanceof Error ? exc.message : '服务状态暂不可用'
  } finally {
    botLoading.value = false
  }
}

async function loadOverview() {
  if (overviewLoading.value || disposed) return
  overviewLoading.value = true
  try {
    const data = await api.get<StatusOverviewResponse>('/api/status/overview?days=1')
    if (disposed) return
    overview.value = data
    overviewError.value = ''
  } catch (exc) {
    if (disposed) return
    overviewError.value = exc instanceof Error ? exc.message : '主机状态暂不可用'
  } finally {
    overviewLoading.value = false
  }
}

async function loadAlertExplain() {
  if (alertExplainLoading.value || disposed) return
  alertExplainLoading.value = true
  try {
    const data = await api.get<AlertExplainResponse>('/api/status/explain')
    if (disposed) return
    alertExplain.value = data
    alertExplainError.value = ''
  } catch (exc) {
    if (disposed) return
    alertExplainError.value = exc instanceof Error ? exc.message : '告警解释暂不可用'
  } finally {
    alertExplainLoading.value = false
  }
}

async function requestAlertExplain() {
  if (alertExplainLoading.value || disposed) return
  alertExplainLoading.value = true
  alertExplainError.value = ''
  try {
    const data = await api.post<AlertExplainResponse>('/api/status/explain', {})
    if (disposed) return
    alertExplain.value = data
  } catch (exc) {
    if (disposed) return
    alertExplainError.value = exc instanceof Error ? exc.message : '告警解释生成失败'
  } finally {
    alertExplainLoading.value = false
  }
}

function tick() {
  if (document.hidden) return
  void loadBot()
  void loadOverview()
}

function onVisibilityChange() {
  if (!document.hidden) tick()
}

async function requestRestart() {
  const confirmed = await ask({
    title: '重启机器人',
    message:
      '重启会中断当前对话和后台任务，Bot 会在数秒到数十秒内离线。确认现在重启？',
    confirmText: '确认重启',
    cancelText: '取消',
    danger: true,
  })
  if (!confirmed) return
  restartBusy.value = true
  try {
    await api.post<{ ok?: boolean }>('/api/bot-restart')
    toast.push('重启请求已提交，Bot 正在重新启动', 'success')
    await loadBot()
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '重启请求失败', 'error')
  } finally {
    restartBusy.value = false
  }
}

onMounted(() => {
  tick()
  void loadAlertExplain()
  timer = window.setInterval(tick, 10000)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  disposed = true
  if (timer !== undefined) window.clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <div class="status-page">
    <div class="status-grid">
      <SectionCard
        title="服务状态"
        description="Bot 进程、QQ 连接、SnowLuma、RAG 与解析器缓存的实时状态。"
        icon="◧"
        data-test="status-services"
      >
        <template #actions>
          <router-link class="btn sm" to="/tools/services" data-test="status-services-link">
            渲染与知识库
          </router-link>
          <AppButton size="sm" :disabled="botLoading" aria-label="刷新服务状态" @click="loadBot">
            {{ botLoading ? '刷新中…' : '刷新' }}
          </AppButton>
        </template>
        <div v-if="botError" class="notice error status-notice" role="alert">
          <span>服务状态加载失败：{{ botError }}</span>
          <AppButton size="sm" aria-label="重试服务状态" @click="loadBot">重试</AppButton>
        </div>
        <div v-if="!botStatus && !botError" class="notice">正在读取服务状态…</div>
        <div v-else-if="botStatus" class="service-list">
          <div
            v-for="service in services"
            :key="service.key"
            class="service-row"
            :data-test="`status-${service.key}`"
          >
            <div class="service-main">
              <StatusDot :tone="service.tone" />
              <span class="service-label">{{ service.label }}</span>
              <span class="service-state">{{ service.value }}</span>
            </div>
            <p v-if="service.detail" class="service-detail">{{ service.detail }}</p>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        title="主机资源"
        description="面板所在主机的 CPU、内存、磁盘与运行时长。"
        icon="▤"
        data-test="status-host"
      >
        <template #actions>
          <AppButton size="sm" :disabled="overviewLoading" aria-label="刷新主机资源" @click="loadOverview">
            {{ overviewLoading ? '刷新中…' : '刷新' }}
          </AppButton>
        </template>
        <div v-if="overviewError" class="notice error status-notice" role="alert">
          <span>主机资源加载失败：{{ overviewError }}</span>
          <AppButton size="sm" aria-label="重试主机资源" @click="loadOverview">重试</AppButton>
        </div>
        <div v-if="!overview && !overviewError" class="notice">正在读取主机资源…</div>
        <div v-else-if="overview?.enabled === false" class="notice">
          状态采样已关闭，主机资源暂不可用。
        </div>
        <div v-else-if="!hasLive" class="notice">资源数据暂不可用。</div>
        <template v-else>
          <div class="zone-grid">
            <div class="metric" data-test="host-cpu">
              <span>CPU</span>
              <strong>{{ percentText(live?.cpu?.percent) }}</strong>
              <small v-if="cpuDetail">{{ cpuDetail }}</small>
            </div>
            <div class="metric" data-test="host-memory">
              <span>内存</span>
              <strong>{{ percentText(live?.memory?.percent) }}</strong>
              <small v-if="memoryDetail">{{ memoryDetail }}</small>
            </div>
            <div class="metric">
              <span>负载</span>
              <strong>{{ text(live?.load) || '暂不可用' }}</strong>
              <small>{{ live?.cpu?.cores ? `${live?.cpu?.cores} 核处理器` : '每核负载' }}</small>
            </div>
            <div class="metric">
              <span>运行时长</span>
              <strong>{{ formatDuration(live?.uptime) }}</strong>
              <small>自系统启动</small>
            </div>
            <div class="metric">
              <span>温度</span>
              <strong>{{ temperatureText }}</strong>
              <small>CPU 温度</small>
            </div>
          </div>

          <div class="disk-block">
            <h3 class="block-title">磁盘</h3>
            <div v-if="!disks.length" class="notice">磁盘信息暂不可用。</div>
            <ul v-else class="disk-list list-reset" aria-label="磁盘使用情况">
              <li
                v-for="(disk, index) in disks"
                :key="`${disk.mount || disk.path || index}`"
                class="disk-row"
                data-test="host-disk"
              >
                <div class="disk-head">
                  <span>{{ diskName(disk, index) }}</span>
                  <strong>{{ percentText(disk.percent) }}</strong>
                </div>
                <div class="bar" aria-hidden="true">
                  <i :style="{ width: barWidth(disk.percent) }" />
                </div>
                <small>{{ diskDetail(disk) }}</small>
              </li>
            </ul>
          </div>
        </template>
      </SectionCard>
    </div>

    <SectionCard
      title="重启 Bot"
      description="重启会短暂中断服务，请确认当前没有进行中的对话或任务。"
      icon="↻"
      data-test="status-restart"
    >
      <div class="restart-row">
        <div class="restart-state">
          <StatusDot :tone="restartTone" />
          <span>{{ restartText }}</span>
        </div>
        <AppButton
          variant="danger"
          :disabled="restartDisabled"
          aria-describedby="restart-warning"
          @click="requestRestart"
        >
          {{ restartButtonLabel }}
        </AppButton>
      </div>
      <p id="restart-warning" class="text-hint restart-warning">
        重启会中断当前对话和后台任务，Bot 会在数秒到数十秒内离线。仅在确认需要恢复服务时使用。
      </p>
      <div v-if="text(restart?.error)" class="notice error" role="alert">
        重启失败：{{ restart?.error }}
      </div>
      <div v-else-if="restart?.available === false" class="notice">
        当前部署环境不支持自动重启，请在服务器上手动重启 Bot 进程。
      </div>
    </SectionCard>

    <SectionCard
      title="系统信息"
      description="面板与 Bot 所在主机的系统与进程信息。"
      icon="⌘"
      data-test="status-system"
    >
      <div v-if="!overview && !overviewError" class="notice">正在读取系统信息…</div>
      <div v-else-if="overview?.enabled === false" class="notice">
        状态采样已关闭，系统信息暂不可用。
      </div>
      <div v-else-if="!overview" class="notice">系统信息暂不可用。</div>
      <dl v-else class="facts">
        <div class="fact">
          <dt>主机名</dt>
          <dd>{{ systemValue(systemHost) }}</dd>
        </div>
        <div class="fact">
          <dt>操作系统</dt>
          <dd>{{ systemValue(system?.os) }}</dd>
        </div>
        <div class="fact">
          <dt>架构</dt>
          <dd>{{ systemValue(system?.arch) }}</dd>
        </div>
        <div class="fact">
          <dt>Python</dt>
          <dd>{{ systemValue(system?.python_version, '暂不可用') }}</dd>
        </div>
        <div class="fact">
          <dt>进程 PID</dt>
          <dd>{{ numeric(system?.pid) === null ? '暂不可用' : String(system?.pid) }}</dd>
        </div>
        <div class="fact">
          <dt>系统启动时间</dt>
          <dd>{{ formatTime(system?.boot_time) }}</dd>
        </div>
      </dl>
    </SectionCard>

    <SectionCard
      title="最近事件"
      description="最近 24 小时内记录的告警、恢复与运行事件。"
      icon="≡"
      data-test="status-events"
    >
      <div v-if="overviewError" class="notice error status-notice" role="alert">
        <span>最近事件加载失败：{{ overviewError }}</span>
        <AppButton size="sm" aria-label="重试最近事件" @click="loadOverview">重试</AppButton>
      </div>
      <div v-if="!overview && !overviewError" class="notice">正在读取最近事件…</div>
      <div v-else-if="overview?.enabled === false" class="notice">
        状态采样已关闭，暂无事件记录。
      </div>
      <div v-else-if="!overview" class="notice">最近事件暂不可用。</div>
      <div v-else-if="!events.length" class="notice">最近没有记录到事件。</div>
      <ul v-else class="event-list list-reset">
        <li
          v-for="(event, index) in events"
          :key="`${eventTimestamp(event) ?? index}-${event.id ?? index}`"
          class="event-row"
        >
          <div class="event-top">
            <span class="event-title">
              <StatusDot :tone="eventTone(event)" />
              {{ eventTitle(event) }}
            </span>
            <time class="event-time">{{ eventTime(event) }}</time>
          </div>
          <p v-if="text(event.detail)" class="event-detail">{{ event.detail }}</p>
          <div v-if="eventKind(event) || eventResolved(event)" class="event-tags">
            <span v-if="eventKind(event)" class="pill">{{ eventKind(event) }}</span>
            <span v-if="eventResolved(event)" class="pill">已恢复</span>
          </div>
        </li>
      </ul>
    </SectionCard>

    <SectionCard
      title="解释最近告警"
      description="只读解释最近 24 小时的状态事件，附排查建议与日志入口；不会自动修复或执行命令。"
      icon="✧"
      data-test="status-alert-explain"
    >
      <template #actions>
        <AppButton
          size="sm"
          :disabled="alertExplainLoading"
          :aria-busy="alertExplainLoading"
          aria-label="生成或刷新告警解释"
          data-test="alert-explain-refresh"
          @click="requestAlertExplain"
        >
          {{ alertExplainLoading ? '解释中…' : alertExplainGenerated ? '重新解释' : '解释最近告警' }}
        </AppButton>
      </template>
      <div v-if="alertExplainError" class="notice error status-notice" role="alert">
        <span>告警解释加载失败：{{ alertExplainError }}</span>
        <AppButton size="sm" aria-label="重试告警解释" @click="loadAlertExplain">重试</AppButton>
      </div>
      <div v-if="alertExplainLoading && !alertExplain" class="notice" role="status">
        正在生成告警解释…
      </div>
      <div v-else-if="!alertExplain && !alertExplainError" class="notice" role="status">
        正在读取告警解释…
      </div>
      <template v-else-if="alertExplain">
        <p v-if="alertExplainMeta" class="alert-explain-meta">{{ alertExplainMeta }}</p>
        <div v-if="alertExplainFallback" class="notice error" role="status" data-test="alert-explain-fallback">
          {{ text(alertExplain.note) || `AI 解释暂不可用（${text(alertExplain.error)}）。` }}
        </div>
        <div v-else-if="text(alertExplain.error)" class="notice error" role="alert">
          {{ alertExplain.error }}
        </div>
        <div
          v-if="!alertExplainGenerated && alertExplainEvents.length"
          class="notice"
          data-test="alert-explain-idle"
        >
          {{ text(alertExplain.note) || '尚未生成 AI 解释。' }}
        </div>
        <div v-if="alertExplain.empty" class="notice">
          {{ text(alertExplain.note) || '最近没有记录到状态事件。' }}
        </div>
        <template v-else>
          <div v-if="alertExplainBullets.length" class="alert-explain-block">
            <h3 class="block-title">事件解释</h3>
            <ul class="alert-explain-list" aria-label="告警事件解释">
              <li
                v-for="(bullet, index) in alertExplainBullets"
                :key="index"
                data-test="alert-explain-bullet"
              >
                {{ bullet }}
              </li>
            </ul>
          </div>
          <div v-if="alertExplainSuggestions.length" class="alert-explain-block">
            <h3 class="block-title">排查建议</h3>
            <ul class="alert-explain-list" aria-label="告警排查建议">
              <li
                v-for="(suggestion, index) in alertExplainSuggestions"
                :key="index"
                data-test="alert-explain-suggestion"
              >
                {{ suggestion }}
              </li>
            </ul>
          </div>
          <p class="alert-explain-log">
            <a :href="alertExplainLogHref" data-test="alert-explain-log">
              查看{{ alertExplainLogLabel }}<template v-if="alertExplainLogName">（{{ alertExplainLogName }}）</template>
            </a>
            <span v-if="numeric(alertExplain.total_events) !== null">
              · 共 {{ alertExplain.total_events }} 条事件
              <template v-if="alertExplain.truncated">（已截断）</template>
            </span>
          </p>
          <div v-if="alertExplainShowRaw" class="alert-explain-block">
            <h3 class="block-title">原始事件</h3>
            <ul class="alert-explain-events list-reset" aria-label="原始告警事件">
              <li
                v-for="(event, index) in alertExplainEvents"
                :key="`${event.ts ?? index}-${event.id ?? index}`"
                class="event-row"
                data-test="alert-explain-event"
              >
                <div class="event-top">
                  <span class="event-title">
                    <StatusDot :tone="eventTone(event)" />
                    {{ eventTitle(event) }}
                  </span>
                  <time class="event-time">{{ eventTime(event) }}</time>
                </div>
                <p v-if="text(event.detail)" class="event-detail">{{ event.detail }}</p>
                <div v-if="eventKind(event) || event.resolved" class="event-tags">
                  <span v-if="eventKind(event)" class="pill">{{ eventKind(event) }}</span>
                  <span v-if="event.resolved" class="pill">已恢复</span>
                </div>
              </li>
            </ul>
          </div>
        </template>
      </template>
    </SectionCard>
  </div>
</template>

<style scoped>
.status-page {
  display: grid;
  gap: var(--gap-card);
}

.status-page > .card + .card,
.status-grid > .card + .card {
  margin-top: 0;
}

.status-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--gap-grid);
  align-items: start;
}

.status-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.status-page .notice {
  overflow-wrap: anywhere;
}

.service-list {
  display: grid;
  gap: 2px;
}

.service-row {
  min-width: 0;
  padding: 11px 0;
  border-bottom: 1px solid var(--line-faint);
}

.service-row:first-child {
  padding-top: 0;
}

.service-row:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.service-main {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  flex-wrap: wrap;
}

.service-label {
  color: var(--text-5);
  font-size: var(--fs-13);
}

.service-state {
  margin-left: auto;
  font-size: var(--fs-13);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.service-detail {
  margin: 4px 0 0 17px;
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.metric small {
  display: block;
  margin-top: 3px;
  color: var(--text-8);
  font-size: var(--fs-11);
  overflow-wrap: anywhere;
}

.disk-block {
  margin-top: 16px;
}

.block-title {
  margin: 0 0 8px;
  font-size: var(--fs-14);
}

.disk-list {
  display: grid;
  gap: 10px;
}

.disk-row {
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-3);
}

.disk-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: var(--fs-13);
}

.disk-head span {
  min-width: 0;
  overflow-wrap: anywhere;
}

.disk-head strong {
  font-variant-numeric: tabular-nums;
}

.disk-row .bar {
  margin: 8px 0 6px;
}

.disk-row small {
  color: var(--text-8);
  font-size: var(--fs-11);
  overflow-wrap: anywhere;
}

.restart-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.restart-state {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-5);
  font-size: var(--fs-13);
  min-width: 0;
}

.restart-warning {
  margin: 10px 0 0;
}

.restart-row + .notice,
.restart-warning + .notice {
  margin-top: 12px;
}

.facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin: 0;
}

.fact {
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.fact dt {
  color: var(--text-7);
  font-size: var(--fs-12);
}

.fact dd {
  margin: 4px 0 0;
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.event-list {
  display: grid;
  gap: 2px;
}

.event-row {
  min-width: 0;
  padding: 10px 0;
  border-bottom: 1px solid var(--line-faint);
}

.event-row:first-child {
  padding-top: 0;
}

.event-row:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.event-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.event-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: var(--fs-13);
  font-weight: 500;
  overflow-wrap: anywhere;
}

.event-time {
  color: var(--text-9);
  font-size: var(--fs-11);
  white-space: nowrap;
}

.event-detail {
  margin: 4px 0 0 16px;
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.event-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.alert-explain-meta {
  margin: 0 0 10px;
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.alert-explain-block {
  margin-top: 14px;
}

.alert-explain-block .block-title {
  margin-top: 0;
}

.alert-explain-list {
  display: grid;
  gap: 6px;
  margin: 0;
  padding-left: 20px;
  color: var(--text-5);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.alert-explain-list li::marker {
  color: var(--text-9);
}

.alert-explain-log {
  margin: 14px 0 0;
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.alert-explain-log a {
  color: var(--accent);
}

.alert-explain-events {
  display: grid;
  gap: 2px;
}

@media (max-width: 1024px) {
  .status-grid {
    grid-template-columns: 1fr;
  }
}
</style>
