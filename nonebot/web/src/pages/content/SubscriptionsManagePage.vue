<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type PushItem = {
  id: number
  kind: string
  target: string
  city: string
  clock: string
  last_date: string
}

type EpicTarget = { kind: string; id: string }

type BiliSub = {
  uid: string
  name: string
  subscribed_at: number
  last_check: number
  error_code: string
  error: string
  gap: boolean
  deliveries: Record<string, number>
}

type BiliSession = {
  bot: string
  kind: string
  target: string
  target_allowed: boolean | null
  subscriptions: BiliSub[]
  deliveries: Record<string, number>
}

type BiliData = {
  available: boolean
  reason: string
  source_stopped: boolean
  checked_at: number
  totals: {
    sessions: number
    subscriptions: number
    uids: number
    deliveries: Record<string, number>
  }
  sessions: BiliSession[]
  config: { enabled: boolean | null; interval: number | null }
  targets: string[]
  targets_editable: boolean
}

type DisasterWindow = { events: number; pushed: number }

type DisasterEvent = {
  event_key: string
  kind: string
  title: string
  status: string
  place: string
  last_seen: number
  pushes: number
  push_ok: number
  push_fail: number
}

const KIND_OPTIONS: ListboxOption[] = [
  { value: 'group', label: '群聊' },
  { value: 'private', label: '私聊' },
]
const COUNTRY_OPTIONS: ListboxOption[] = [
  { value: 'CN', label: '中国区（CN）' },
  { value: 'US', label: '美区（US）' },
]
const DEFAULT_WEATHER_COLORS = ['白色', '蓝色', '黄色', '橙色', '红色']
const DEFAULT_TSUNAMI_LEVELS = ['信息', '蓝色', '黄色', '橙色', '红色']
const DELIVERY_LABELS: Array<[string, string]> = [
  ['pending', '待发'],
  ['retry', '重试'],
  ['sending', '发送中'],
  ['unknown', '送达未知'],
  ['failed', '失败'],
  ['sent', '已发'],
  ['skipped', '过期跳过'],
]

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const stateLoading = ref(true)
const stateError = ref('')
const stateLoaded = ref(false)

const weatherHost = ref('')
const weatherKey = ref('')
const weatherConfigured = ref(false)
const weatherBusy = ref(false)
const weatherError = ref('')
const pushes = ref<PushItem[]>([])
const pushForm = reactive({ kind: 'group', target: '', city: '', clock: '' })
const pushBusy = ref(false)
const pushesError = ref('')

const epicLoading = ref(true)
const epicError = ref('')
const epicBusy = ref(false)
const epicForm = reactive({
  country: 'CN',
  poll_minutes: '30',
  push_enabled: true,
  include_upcoming: true,
  card_enabled: true,
})
const epicTargets = ref<EpicTarget[]>([])
const epicTargetForm = reactive({ kind: 'group', id: '' })
const epicTargetBusy = ref(false)
const epicTestBusy = ref(false)
const epicNotice = ref('')

const biliLoading = ref(true)
const biliError = ref('')
const bili = ref<BiliData | null>(null)
const biliForm = reactive({ bot: '', kind: 'group', target: '' })
const biliBusy = ref(false)
const biliNotice = ref('')

const disasterLoading = ref(true)
const disasterError = ref('')
const disasterLoaded = ref(false)
const disaster = reactive({
  enabled: true,
  quakeEnabled: true,
  jianEnabled: true,
  jianConfigured: false,
  jianToken: '',
  jianExpiry: '',
  jianClear: false,
  eqscEnabled: true,
  eqscConfigured: false,
  eqscToken: '',
  eqscExpiry: '',
  eqscPoll: '120',
  eqscClear: false,
  renderEnabled: true,
  renderUrl: '',
  renderTimeout: '20',
  localEnabled: false,
  province: '',
  city: '',
  latitude: '0',
  longitude: '0',
  pushEnabled: true,
  groupId: '',
  ownerId: '',
  weatherColor: '黄色',
  typhoonDistance: '1200',
  tsunamiLevel: '信息',
  earthquakeMag: '4.5',
  earthquakeDistance: '1000',
})
const disasterOptions = reactive({
  weatherColors: [...DEFAULT_WEATHER_COLORS],
  tsunamiLevels: [...DEFAULT_TSUNAMI_LEVELS],
})
const disasterBusy = ref(false)
const disasterNotice = ref('')
const historyEvents = ref<DisasterEvent[]>([])
const historyStats = ref<{ h24: DisasterWindow; h7: DisasterWindow } | null>(null)
const historyLoading = ref(true)
const historyError = ref('')
const renderBusy = ref(false)
const renderStatus = ref('')
const renderError = ref('')

const countryOptions = computed<ListboxOption[]>(() => {
  const options = [...COUNTRY_OPTIONS]
  if (epicForm.country && !options.some((option) => option.value === epicForm.country)) {
    options.push({ value: epicForm.country, label: epicForm.country })
  }
  return options
})
const weatherColorOptions = computed<ListboxOption[]>(() =>
  disasterOptions.weatherColors.map((value) => ({ value, label: value })),
)
const tsunamiLevelOptions = computed<ListboxOption[]>(() =>
  disasterOptions.tsunamiLevels.map((value) => ({ value, label: value })),
)
const biliNotes = computed(() => {
  const data = bili.value
  if (!data) return []
  const notes: string[] = []
  if (data.config.enabled === false) notes.push('插件已关闭，现有订阅不会检查或投递')
  else if (data.config.enabled === true) notes.push('插件已启用')
  if (data.config.interval) notes.push(`检查间隔 ${data.config.interval} 秒`)
  if (data.checked_at) notes.push(`最近检查 ${formatEpoch(data.checked_at)}`)
  if (data.source_stopped) notes.push('B站来源已暂停，恢复前不检查也不投递')
  return notes
})
const biliSummary = computed(() => {
  const data = bili.value
  if (!data) return ''
  if (!data.available) return '尚未初始化'
  const counts = data.totals.deliveries
  const waiting = (counts.pending ?? 0) + (counts.retry ?? 0)
  return `${data.totals.sessions} 个会话 · ${data.totals.subscriptions} 条订阅 · ${data.totals.uids} 个 UP 主 · 待发 ${waiting} · 失败 ${counts.failed ?? 0}`
})
const historyStatsText = computed(() => {
  const stats = historyStats.value
  if (!stats) return ''
  return `24h ${stats.h24.events} 条 / 推送 ${stats.h24.pushed} · 7d ${stats.h7.events} 条 / 推送 ${stats.h7.pushed}`
})

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function record(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {}
}

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value.trim() : fallback
}

function numberOr(value: unknown, fallback: number): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : fallback
  if (typeof value !== 'string' || value.trim() === '') return fallback
  const number = Number(value)
  return Number.isFinite(number) ? number : fallback
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function stringList(value: unknown, fallback: string[]): string[] {
  if (!Array.isArray(value)) return [...fallback]
  const list = value.filter((item): item is string => typeof item === 'string' && item.trim() !== '')
  return list.length ? list : [...fallback]
}

function formatEpoch(value: number): string {
  if (!value) return '—'
  const date = new Date(value * 1000)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { hour12: false })
}

function kindLabel(kind: string): string {
  return kind === 'private' ? '私聊' : '群聊'
}

function parsePush(value: unknown): PushItem | null {
  if (!isRecord(value)) return null
  const id = Number(value.id)
  if (!Number.isInteger(id)) return null
  return {
    id,
    kind: text(value.kind) || 'group',
    target: text(value.target),
    city: text(value.city),
    clock: text(value.clock),
    last_date: text(value.last_date),
  }
}

function parseEpicTarget(value: unknown): EpicTarget | null {
  if (!isRecord(value)) return null
  const kind = text(value.kind)
  const id = text(value.id)
  if (!id || (kind !== 'group' && kind !== 'private')) return null
  return { kind, id }
}

function applyEpicConfig(value: unknown): void {
  if (!isRecord(value)) return
  epicForm.country = text(value.country) || 'CN'
  const poll = numberOr(value.poll_minutes, 30)
  epicForm.poll_minutes = String(Math.min(180, Math.max(5, Math.trunc(poll))))
  epicForm.push_enabled = value.push_enabled !== false
  epicForm.include_upcoming = value.include_upcoming !== false
  epicForm.card_enabled = value.card_enabled !== false
  epicTargets.value = Array.isArray(value.targets)
    ? value.targets
        .map(parseEpicTarget)
        .filter((target): target is EpicTarget => target !== null)
    : []
}

function applyWeatherState(data: Record<string, unknown>): void {
  const weather = record(data.weather)
  weatherHost.value = text(weather.host)
  weatherConfigured.value = weather.configured === true
  pushes.value = Array.isArray(data.pushes)
    ? data.pushes.map(parsePush).filter((item): item is PushItem => item !== null)
    : []
}

async function loadState(): Promise<void> {
  stateLoading.value = true
  epicLoading.value = true
  stateError.value = ''
  epicError.value = ''
  try {
    const state = record(await api.get<unknown>('/api/state'))
    applyWeatherState(state)
    applyEpicConfig(state.epic)
    stateLoaded.value = true
  } catch (exc) {
    const message = errorText(exc, '订阅配置加载失败')
    stateError.value = message
    epicError.value = message
  } finally {
    stateLoading.value = false
    epicLoading.value = false
  }
}

async function refreshWeatherState(): Promise<void> {
  stateError.value = ''
  try {
    const state = record(await api.get<unknown>('/api/state'))
    applyWeatherState(state)
    stateLoaded.value = true
  } catch (exc) {
    stateError.value = errorText(exc, '天气配置加载失败')
  }
}

async function refreshEpic(): Promise<void> {
  epicError.value = ''
  try {
    const state = record(await api.get<unknown>('/api/state'))
    applyEpicConfig(state.epic)
    stateLoaded.value = true
  } catch (exc) {
    epicError.value = errorText(exc, 'Epic 配置加载失败')
  }
}

async function saveWeather(): Promise<void> {
  if (weatherBusy.value) return
  const host = weatherHost.value.trim()
  if (!host) {
    weatherError.value = '请填写 API Host'
    return
  }
  weatherBusy.value = true
  weatherError.value = ''
  try {
    await api.post('/api/weather', { host, key: weatherKey.value })
    weatherKey.value = ''
    toast.push('天气配置已保存', 'success')
    await refreshWeatherState()
  } catch (exc) {
    weatherError.value = errorText(exc, '天气配置保存失败')
  } finally {
    weatherBusy.value = false
  }
}

async function addPush(): Promise<void> {
  if (pushBusy.value) return
  const target = pushForm.target.trim()
  const city = pushForm.city.trim()
  const clock = pushForm.clock.trim()
  if (!/^\d+$/.test(target)) {
    pushesError.value = '接收对象须为数字 QQ 号或群号'
    return
  }
  if (!city || city.length > 40) {
    pushesError.value = '城市不能为空，且不超过 40 个字符'
    return
  }
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(clock)) {
    pushesError.value = '推送时间须为 HH:MM'
    return
  }
  pushBusy.value = true
  pushesError.value = ''
  try {
    await api.post('/api/push', { kind: pushForm.kind, target, city, clock })
    toast.push('天气推送已添加', 'success')
    await refreshWeatherState()
  } catch (exc) {
    pushesError.value = errorText(exc, '推送配置无效')
  } finally {
    pushBusy.value = false
  }
}

async function removePush(item: PushItem): Promise<void> {
  const ok = await ask({
    title: '删除天气推送',
    message: `删除 ${kindLabel(item.kind)} ${item.target} 的 ${item.clock} ${item.city} 推送？`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  pushBusy.value = true
  pushesError.value = ''
  try {
    await api.post('/api/push', { action: 'delete', id: item.id })
    toast.push('天气推送已删除', 'success')
    await refreshWeatherState()
  } catch (exc) {
    pushesError.value = errorText(exc, '推送配置无效')
  } finally {
    pushBusy.value = false
  }
}

async function saveEpic(): Promise<void> {
  if (epicBusy.value) return
  const poll = Number(epicForm.poll_minutes)
  if (!Number.isInteger(poll) || poll < 5 || poll > 180) {
    epicError.value = '轮询间隔须为 5 到 180 的整数分钟'
    return
  }
  epicBusy.value = true
  epicError.value = ''
  epicNotice.value = ''
  try {
    await api.post('/api/epic', {
      action: 'save',
      country: epicForm.country,
      poll_minutes: poll,
      push_enabled: epicForm.push_enabled,
      include_upcoming: epicForm.include_upcoming,
      card_enabled: epicForm.card_enabled,
    })
    toast.push('Epic 设置已保存', 'success')
    await refreshEpic()
  } catch (exc) {
    epicError.value = errorText(exc, 'Epic 设置保存失败')
  } finally {
    epicBusy.value = false
  }
}

async function addEpicTarget(): Promise<void> {
  if (epicTargetBusy.value) return
  const id = epicTargetForm.id.trim()
  if (!/^[1-9][0-9]{4,19}$/.test(id)) {
    epicError.value = '推送目标须为 5 到 20 位 QQ 号或群号'
    return
  }
  epicTargetBusy.value = true
  epicError.value = ''
  try {
    await api.post('/api/epic', { action: 'add', kind: epicTargetForm.kind, id })
    epicTargetForm.id = ''
    toast.push('Epic 推送目标已添加', 'success')
    await refreshEpic()
  } catch (exc) {
    epicError.value = errorText(exc, 'Epic 推送目标添加失败')
  } finally {
    epicTargetBusy.value = false
  }
}

async function removeEpicTarget(target: EpicTarget): Promise<void> {
  const ok = await ask({
    title: '删除 Epic 推送目标',
    message: `移除 ${kindLabel(target.kind)} ${target.id} 的 Epic 推送？`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  epicTargetBusy.value = true
  epicError.value = ''
  try {
    await api.post('/api/epic', { action: 'delete', kind: target.kind, id: target.id })
    toast.push('Epic 推送目标已删除', 'success')
    await refreshEpic()
  } catch (exc) {
    epicError.value = errorText(exc, 'Epic 推送目标删除失败')
  } finally {
    epicTargetBusy.value = false
  }
}

async function testEpic(): Promise<void> {
  const ok = await ask({
    title: '立即推送 Epic 免费信息',
    message: '立即向所有推送目标发送当前 Epic 免费信息？机器人需要在线处理。',
    confirmText: '立即推送',
  })
  if (!ok) return
  epicTestBusy.value = true
  epicError.value = ''
  epicNotice.value = ''
  try {
    await api.post('/api/epic', { action: 'test' })
    epicNotice.value = '已请求立即推送，机器人会在 30 秒内处理'
    toast.push(epicNotice.value, 'success')
  } catch (exc) {
    epicError.value = errorText(exc, '立即推送请求失败')
  } finally {
    epicTestBusy.value = false
  }
}

function parseDeliveries(value: unknown): Record<string, number> {
  const out: Record<string, number> = {}
  if (!isRecord(value)) return out
  for (const [key, count] of Object.entries(value)) {
    const number = Number(count)
    if (Number.isFinite(number)) out[key] = number
  }
  return out
}

function parseBiliSub(value: unknown): BiliSub | null {
  if (!isRecord(value)) return null
  const uid = text(value.uid)
  if (!uid) return null
  return {
    uid,
    name: text(value.name),
    subscribed_at: numberOr(value.subscribed_at, 0),
    last_check: numberOr(value.last_check, 0),
    error_code: text(value.error_code),
    error: text(value.error),
    gap: value.gap === true,
    deliveries: parseDeliveries(value.deliveries),
  }
}

function parseBiliSession(value: unknown): BiliSession | null {
  if (!isRecord(value)) return null
  const target = text(value.target)
  if (!target) return null
  const kind = text(value.kind) === 'private' ? 'private' : 'group'
  const allowed = value.target_allowed
  return {
    bot: text(value.bot),
    kind,
    target,
    target_allowed: allowed === true ? true : allowed === false ? false : null,
    subscriptions: Array.isArray(value.subscriptions)
      ? value.subscriptions
          .map(parseBiliSub)
          .filter((sub): sub is BiliSub => sub !== null)
      : [],
    deliveries: parseDeliveries(value.deliveries),
  }
}

function parseBili(value: unknown): BiliData {
  const data = record(value)
  const totals = record(data.totals)
  const config = record(data.config)
  const targets = Array.isArray(data.targets)
    ? data.targets.filter((item): item is string => typeof item === 'string')
    : []
  return {
    available: data.available !== false,
    reason: text(data.reason),
    source_stopped: data.source_stopped === true,
    checked_at: numberOr(data.checked_at, 0),
    totals: {
      sessions: numberOr(totals.sessions, 0),
      subscriptions: numberOr(totals.subscriptions, 0),
      uids: numberOr(totals.uids, 0),
      deliveries: parseDeliveries(totals.deliveries),
    },
    sessions: Array.isArray(data.sessions)
      ? data.sessions
          .map(parseBiliSession)
          .filter((session): session is BiliSession => session !== null)
      : [],
    config: {
      enabled: typeof config.enabled === 'boolean' ? config.enabled : null,
      interval: typeof config.interval === 'number' && Number.isFinite(config.interval)
        ? config.interval
        : null,
    },
    targets,
    targets_editable: data.targets_editable !== false,
  }
}

function applyBili(data: BiliData): void {
  bili.value = data
  if (!biliForm.bot) {
    const firstTarget = data.targets[0]?.split(':')[0] ?? ''
    biliForm.bot = firstTarget || data.sessions[0]?.bot || ''
  }
}

async function loadBili(): Promise<void> {
  biliLoading.value = true
  biliError.value = ''
  try {
    applyBili(parseBili(await api.get<unknown>('/api/bilibili')))
  } catch (exc) {
    biliError.value = errorText(exc, 'B 站订阅状态加载失败')
  } finally {
    biliLoading.value = false
  }
}

async function addBiliTarget(): Promise<void> {
  if (biliBusy.value) return
  const data = bili.value
  if (!data?.targets_editable) return
  const bot = biliForm.bot.trim()
  const target = biliForm.target.trim()
  if (!/^[1-9][0-9]{0,19}$/.test(bot) || !/^[1-9][0-9]{0,19}$/.test(target)) {
    biliError.value = '机器人 QQ 和群号/QQ 号必须是 1 到 20 位数字'
    return
  }
  biliBusy.value = true
  biliError.value = ''
  biliNotice.value = ''
  try {
    await api.post('/api/bilibili/targets', {
      action: 'add',
      bot,
      kind: biliForm.kind,
      target,
    })
    biliForm.target = ''
    biliNotice.value = '已保存；重启机器人后生效。'
    toast.push(biliNotice.value, 'success')
    await loadBili()
  } catch (exc) {
    biliError.value = errorText(exc, '接收目标添加失败')
  } finally {
    biliBusy.value = false
  }
}

function biliTargetLabel(value: string): string {
  const parts = value.split(':')
  if (parts.length !== 3) return value
  return `${kindLabel(parts[1])} ${parts[2]} · 机器人 ${parts[0]}`
}

async function removeBiliTarget(value: string): Promise<void> {
  const data = bili.value
  if (!data?.targets_editable) return
  const parts = value.split(':')
  if (parts.length !== 3) {
    biliError.value = '接收目标格式异常，请刷新后重试'
    return
  }
  const ok = await ask({
    title: '移除 B站接收目标',
    message: `从 BILI_TARGETS 移除 ${biliTargetLabel(value)}？重启机器人后生效。`,
    confirmText: '移除',
    danger: true,
  })
  if (!ok) return
  biliBusy.value = true
  biliError.value = ''
  biliNotice.value = ''
  try {
    await api.post('/api/bilibili/targets', {
      action: 'remove',
      bot: parts[0],
      kind: parts[1],
      target: parts[2],
    })
    biliNotice.value = '已移除；重启机器人后生效。'
    toast.push(biliNotice.value, 'success')
    await loadBili()
  } catch (exc) {
    biliError.value = errorText(exc, '接收目标移除失败')
  } finally {
    biliBusy.value = false
  }
}

function deliveryText(deliveries: Record<string, number>): string {
  const parts: string[] = []
  for (const [key, label] of DELIVERY_LABELS) {
    const count = deliveries[key]
    if (count) parts.push(`${label} ${count}`)
  }
  return parts.join(' · ') || '暂无投递'
}

function subscriptionProblem(sub: BiliSub): string {
  const problems: string[] = []
  if (sub.error) {
    problems.push(sub.error_code ? `${sub.error}（${sub.error_code}）` : sub.error)
  } else if (sub.error_code) {
    problems.push(`最近一次检查失败：${sub.error_code}`)
  }
  if (sub.gap && sub.error_code !== 'SCAN_GAP') {
    problems.push('检查不完整，可能漏掉动态')
  }
  return problems.join('；')
}

function applyDisaster(value: unknown): void {
  const data = record(value)
  const sources = record(data.sources)
  const jian = record(sources.jian)
  const eqsc = record(sources.eqsc)
  const quake = record(sources.earthquake_free)
  const render = record(data.render)
  const local = record(data.local)
  const push = record(data.push)
  const filters = record(data.filters)
  const options = record(data.options)

  disaster.enabled = data.enabled !== false
  disaster.quakeEnabled = quake.enabled !== false
  disaster.jianEnabled = jian.enabled !== false
  disaster.jianConfigured = jian.token_configured === true
  disaster.jianToken = ''
  disaster.jianExpiry = text(jian.token_expires_at)
  disaster.jianClear = false
  disaster.eqscEnabled = eqsc.enabled !== false
  disaster.eqscConfigured = eqsc.token_configured === true
  disaster.eqscToken = ''
  disaster.eqscExpiry = text(eqsc.token_expires_at)
  disaster.eqscPoll = String(numberOr(eqsc.poll_seconds, 120))
  disaster.eqscClear = false
  disaster.renderEnabled = render.enabled !== false
  disaster.renderUrl = text(render.remote_url)
  disaster.renderTimeout = String(numberOr(render.timeout_seconds, 20))
  disaster.localEnabled = local.enabled === true
  disaster.province = text(local.province)
  disaster.city = text(local.city)
  disaster.latitude = String(numberOr(local.latitude, 0))
  disaster.longitude = String(numberOr(local.longitude, 0))
  disaster.pushEnabled = push.enabled !== false
  disaster.groupId = text(push.group_id)
  disaster.ownerId = text(push.owner_id)
  disaster.weatherColor = text(filters.weather_min_color) || '黄色'
  disaster.typhoonDistance = String(numberOr(filters.typhoon_max_distance_km, 1200))
  disaster.tsunamiLevel = text(filters.tsunami_min_level) || '信息'
  disaster.earthquakeMag = String(numberOr(filters.earthquake_min_magnitude, 4.5))
  disaster.earthquakeDistance = String(numberOr(filters.earthquake_max_distance_km, 1000))
  disasterOptions.weatherColors = stringList(options.weather_colors, DEFAULT_WEATHER_COLORS)
  disasterOptions.tsunamiLevels = stringList(options.tsunami_levels, DEFAULT_TSUNAMI_LEVELS)
}

async function loadDisaster(): Promise<void> {
  disasterLoading.value = true
  disasterError.value = ''
  try {
    applyDisaster(await api.get<unknown>('/api/disaster'))
    disasterLoaded.value = true
  } catch (exc) {
    disasterError.value = errorText(exc, '灾害预警配置加载失败')
  } finally {
    disasterLoading.value = false
  }
}

function parseDisasterEvent(value: unknown): DisasterEvent | null {
  if (!isRecord(value)) return null
  const eventKey = text(value.event_key)
  if (!eventKey) return null
  return {
    event_key: eventKey,
    kind: text(value.kind),
    title: text(value.title),
    status: text(value.status),
    place: text(value.place),
    last_seen: numberOr(value.last_seen, 0),
    pushes: numberOr(value.pushes, 0),
    push_ok: numberOr(value.push_ok, 0),
    push_fail: numberOr(value.push_fail, 0),
  }
}

function windowCounts(value: unknown): DisasterWindow {
  const data = record(value)
  return { events: numberOr(data.events, 0), pushed: numberOr(data.pushed, 0) }
}

async function loadHistory(): Promise<void> {
  historyLoading.value = true
  historyError.value = ''
  try {
    const data = record(await api.get<unknown>('/api/disaster/history?limit=20'))
    const stats = record(data.stats)
    const windows = record(stats.windows)
    historyStats.value = {
      h24: windowCounts(windows['24h']),
      h7: windowCounts(windows['7d']),
    }
    historyEvents.value = Array.isArray(data.events)
      ? data.events
          .map(parseDisasterEvent)
          .filter((event): event is DisasterEvent => event !== null)
      : []
  } catch (exc) {
    historyError.value = errorText(exc, '灾害事件历史加载失败')
  } finally {
    historyLoading.value = false
  }
}

function numberField(raw: unknown, label: string, min: number, max: number): number | null {
  const text = typeof raw === 'number' ? String(raw) : typeof raw === 'string' ? raw : ''
  const value = Number(text)
  if (text.trim() === '' || !Number.isFinite(value) || value < min || value > max) {
    disasterError.value = `${label}须在 ${min} 到 ${max} 之间`
    return null
  }
  return value
}

async function saveDisaster(): Promise<void> {
  if (disasterBusy.value) return
  disasterError.value = ''
  disasterNotice.value = ''
  const poll = numberField(disaster.eqscPoll, 'EQSC 轮询间隔', 30, 600)
  if (poll === null) return
  const timeout = numberField(disaster.renderTimeout, '渲染超时', 1, 120)
  if (timeout === null) return
  const latitude = numberField(disaster.latitude, '纬度', -90, 90)
  if (latitude === null) return
  const longitude = numberField(disaster.longitude, '经度', -180, 180)
  if (longitude === null) return
  const typhoon = numberField(disaster.typhoonDistance, '台风最大距离', 0, 5000)
  if (typhoon === null) return
  const magnitude = numberField(disaster.earthquakeMag, '地震最小震级', 0, 10)
  if (magnitude === null) return
  const quakeDistance = numberField(disaster.earthquakeDistance, '地震最大距离', 0, 5000)
  if (quakeDistance === null) return

  const groupId = disaster.groupId.trim()
  const ownerId = disaster.ownerId.trim()
  if (groupId && !/^\d{5,12}$/.test(groupId)) {
    disasterError.value = '运维群号必须是 5 到 12 位 QQ 号或群号'
    return
  }
  if (ownerId && !/^\d{5,12}$/.test(ownerId)) {
    disasterError.value = '主人 QQ 必须是 5 到 12 位数字'
    return
  }

  disasterBusy.value = true
  try {
    const data = record(await api.post<unknown>('/api/disaster', {
      enabled: disaster.enabled,
      sources: {
        jian: {
          enabled: disaster.jianEnabled,
          token: disaster.jianToken.trim(),
          token_expires_at: disaster.jianExpiry,
        },
        eqsc: {
          enabled: disaster.eqscEnabled,
          token: disaster.eqscToken.trim(),
          token_expires_at: disaster.eqscExpiry,
          poll_seconds: poll,
        },
        earthquake_free: { enabled: disaster.quakeEnabled },
      },
      render: { enabled: disaster.renderEnabled, timeout_seconds: timeout },
      local: {
        enabled: disaster.localEnabled,
        province: disaster.province.trim(),
        city: disaster.city.trim(),
        latitude,
        longitude,
      },
      push: { enabled: disaster.pushEnabled, group_id: groupId, owner_id: ownerId },
      filters: {
        weather_min_color: disaster.weatherColor,
        typhoon_max_distance_km: typhoon,
        tsunami_min_level: disaster.tsunamiLevel,
        earthquake_min_magnitude: magnitude,
        earthquake_max_distance_km: quakeDistance,
      },
      clear_jian_token: disaster.jianClear,
      clear_eqsc_token: disaster.eqscClear,
    }))
    if (isRecord(data.config)) applyDisaster(data.config)
    else await loadDisaster()
    disasterLoaded.value = true
    disasterNotice.value = '已保存'
    toast.push('灾害预警配置已保存', 'success')
  } catch (exc) {
    disasterError.value = errorText(exc, '灾害预警配置保存失败')
  } finally {
    disasterBusy.value = false
  }
}

async function checkRender(): Promise<void> {
  if (renderBusy.value) return
  renderBusy.value = true
  renderError.value = ''
  renderStatus.value = ''
  try {
    const data = record(await api.get<unknown>('/api/disaster/render-status'))
    if (data.configured !== true) {
      renderStatus.value = text(data.message) || '未配置'
      return
    }
    if (data.ok === true) {
      const status = record(data.status)
      renderStatus.value = `在线（已渲染 ${numberOr(status.renders, 0)} 次）`
    } else if (data.ready === false) {
      renderStatus.value = '服务在线，浏览器未就绪'
    } else {
      renderStatus.value = `离线：${text(data.message) || '无响应'}`
    }
  } catch (exc) {
    renderError.value = errorText(exc, '渲染服务检查失败')
  } finally {
    renderBusy.value = false
  }
}

onMounted(() => {
  void loadState()
  void loadBili()
  void loadDisaster()
  void loadHistory()
})
</script>

<template>
  <section class="subscriptions-manage" data-test="subscriptions-manage-page">
    <p class="lead">
      这里管理天气、Epic、B站与灾害预警的写入配置；只读的订阅总览仍在
      <router-link :to="{ name: 'subscriptions' }">订阅页</router-link>。
    </p>

    <SectionCard
      title="天气助手"
      description="配置和风天气服务，安排需要的天气提醒。密钥只保存到机器人数据目录，面板不回显。"
      icon="☼"
      data-test="manage-weather"
    >
      <template #actions>
        <AppButton size="sm" :disabled="stateLoading" @click="loadState">刷新</AppButton>
      </template>

      <p v-if="stateError" class="notice error" role="alert" data-test="manage-weather-error">
        {{ stateError }}
      </p>
      <p v-if="weatherError" class="notice error" role="alert" data-test="manage-weather-save-error">
        {{ weatherError }}
      </p>

      <div class="form-grid">
        <AppField id="manage-weather-host" label="API Host" hint="形如 abc.qweatherapi.com；保存时自动去掉 https:// 与末尾斜杠。">
          <input
            id="manage-weather-host"
            v-model="weatherHost"
            type="text"
            autocomplete="off"
            placeholder="你的和风天气 API Host"
            data-test="manage-weather-host"
          />
        </AppField>
        <AppField
          id="manage-weather-key"
          label="API Key"
          :hint="weatherConfigured ? '已配置；留空保持现有密钥' : '未配置；填写后保存'"
        >
          <input
            id="manage-weather-key"
            v-model="weatherKey"
            type="password"
            autocomplete="new-password"
            placeholder="留空保持现有密钥"
            data-test="manage-weather-key"
          />
        </AppField>
      </div>
      <div class="form-actions">
        <AppButton
          variant="primary"
          :disabled="weatherBusy || stateLoading || !stateLoaded"
          data-test="manage-weather-save"
          @click="saveWeather"
        >
          {{ weatherBusy ? '保存中…' : '保存配置' }}
        </AppButton>
        <span class="pill" data-test="manage-weather-state">
          {{ weatherConfigured ? '已设置 API Key' : '尚未设置 API Key' }}
        </span>
      </div>

      <div class="subsection">
        <h3>定时推送 <span class="hint">北京时间</span></h3>
        <p class="hint">添加接收对象后，机器人会按设定时间发送天气预报。</p>
        <div class="inline-form">
          <div class="field">
            <span>接收类型</span>
            <Listbox
              v-model="pushForm.kind"
              :options="KIND_OPTIONS"
              label="接收类型"
              data-test="manage-push-kind"
            />
          </div>
          <AppField id="manage-push-target" label="QQ 号或群号">
            <input
              id="manage-push-target"
              v-model="pushForm.target"
              inputmode="numeric"
              placeholder="QQ 号或群号"
              data-test="manage-push-target"
            />
          </AppField>
          <AppField id="manage-push-city" label="城市" hint="最多 40 个字符。">
            <input
              id="manage-push-city"
              v-model="pushForm.city"
              maxlength="40"
              placeholder="城市"
              data-test="manage-push-city"
            />
          </AppField>
          <AppField id="manage-push-clock" label="推送时间">
            <input
              id="manage-push-clock"
              v-model="pushForm.clock"
              type="time"
              data-test="manage-push-clock"
            />
          </AppField>
          <div class="inline-actions">
            <AppButton
              variant="primary"
              :disabled="pushBusy"
              data-test="manage-push-add"
              @click="addPush"
            >
              添加推送
            </AppButton>
          </div>
        </div>
        <p v-if="pushesError" class="notice error" role="alert" data-test="manage-pushes-error">
          {{ pushesError }}
        </p>
        <ul v-if="pushes.length" class="rows list-reset" data-test="manage-push-list">
          <li v-for="item in pushes" :key="item.id" class="row" data-test="manage-push-row">
            <div class="row-main">
              <strong>{{ kindLabel(item.kind) }} {{ item.target }} · {{ item.city }} · {{ item.clock }}</strong>
              <small>最近发送：{{ item.last_date || '—' }}</small>
            </div>
            <AppButton
              size="sm"
              variant="ghost"
              :disabled="pushBusy"
              data-test="manage-push-delete"
              @click="removePush(item)"
            >
              删除
            </AppButton>
          </li>
        </ul>
        <p v-else class="hint" data-test="manage-push-empty">还没有定时推送。</p>
      </div>
    </SectionCard>

    <SectionCard
      title="Epic 喜加一"
      description="配置 Epic 免费游戏提醒；只在名单变化时推送一次，不按周重复刷屏。"
      icon="✧"
      data-test="manage-epic"
    >
      <template #actions>
        <AppButton size="sm" :disabled="epicLoading" @click="refreshEpic">刷新</AppButton>
      </template>

      <p v-if="epicError" class="notice error" role="alert" data-test="manage-epic-error">
        {{ epicError }}
      </p>
      <p v-if="epicNotice" class="notice" role="status" data-test="manage-epic-notice">
        {{ epicNotice }}
      </p>

      <div class="form-grid">
        <div class="field">
          <span>地区</span>
          <Listbox
            v-model="epicForm.country"
            :options="countryOptions"
            label="地区"
            data-test="manage-epic-country"
          />
        </div>
        <AppField id="manage-epic-poll" label="轮询间隔（分钟）" hint="5 到 180 分钟。">
          <input
            id="manage-epic-poll"
            v-model="epicForm.poll_minutes"
            type="number"
            min="5"
            max="180"
            step="1"
            data-test="manage-epic-poll"
          />
        </AppField>
      </div>
      <div class="switch-row">
        <AppSwitch v-model="epicForm.push_enabled" label="开启定时推送" data-test="manage-epic-push" />
        <AppSwitch v-model="epicForm.include_upcoming" label="附「即将免费」" data-test="manage-epic-upcoming" />
        <AppSwitch v-model="epicForm.card_enabled" label="发送卡片" data-test="manage-epic-card" />
      </div>
      <div class="form-actions">
        <AppButton
          variant="primary"
          :disabled="epicBusy || epicLoading || !stateLoaded"
          data-test="manage-epic-save"
          @click="saveEpic"
        >
          {{ epicBusy ? '保存中…' : '保存设置' }}
        </AppButton>
        <span class="hint" data-test="manage-epic-state">{{ epicTargets.length }} 个目标</span>
      </div>

      <div class="subsection">
        <h3>推送目标 <span class="hint">群聊 / 私聊</span></h3>
        <p class="hint">添加接收对象后，机器人在 Epic 换期时推送一次；最多 50 个目标。</p>
        <div class="inline-form">
          <div class="field">
            <span>接收类型</span>
            <Listbox
              v-model="epicTargetForm.kind"
              :options="KIND_OPTIONS"
              label="接收类型"
              data-test="manage-epic-kind"
            />
          </div>
          <AppField id="manage-epic-target" label="群号或 QQ 号">
            <input
              id="manage-epic-target"
              v-model="epicTargetForm.id"
              inputmode="numeric"
              placeholder="群号或 QQ 号"
              data-test="manage-epic-target"
            />
          </AppField>
          <div class="inline-actions">
            <AppButton
              variant="primary"
              :disabled="epicTargetBusy"
              data-test="manage-epic-add"
              @click="addEpicTarget"
            >
              添加目标
            </AppButton>
            <AppButton
              :disabled="epicTestBusy"
              data-test="manage-epic-test"
              @click="testEpic"
            >
              {{ epicTestBusy ? '请求中…' : '立即推送' }}
            </AppButton>
          </div>
        </div>
        <ul v-if="epicTargets.length" class="rows list-reset" data-test="manage-epic-target-list">
          <li
            v-for="target in epicTargets"
            :key="`${target.kind}:${target.id}`"
            class="row"
            data-test="manage-epic-target-row"
          >
            <div class="row-main">
              <strong>{{ kindLabel(target.kind) }} {{ target.id }}</strong>
            </div>
            <AppButton
              size="sm"
              variant="ghost"
              :disabled="epicTargetBusy"
              data-test="manage-epic-target-delete"
              @click="removeEpicTarget(target)"
            >
              删除
            </AppButton>
          </li>
        </ul>
        <p v-else class="hint" data-test="manage-epic-target-empty">还没有推送目标。</p>
        <p class="hint">「立即推送」需要机器人进程在线；仅超级管理员可用。</p>
      </div>
    </SectionCard>

    <SectionCard
      title="B站动态订阅"
      description="查看每个群聊 / 私聊订阅了哪些 UP 主与投递状态；接收目标可在这里增删，保存后重启机器人生效。"
      icon="▷"
      data-test="manage-bilibili"
    >
      <template #actions>
        <AppButton size="sm" :disabled="biliLoading" @click="loadBili">刷新状态</AppButton>
      </template>

      <p v-if="biliError" class="notice error" role="alert" data-test="manage-bili-error">
        {{ biliError }}
      </p>
      <p v-if="biliLoading" class="hint" data-test="manage-bili-loading">正在读取 B站订阅状态…</p>
      <template v-else-if="bili">
        <p class="status-line" data-test="manage-bili-state">
          <strong data-test="manage-bili-summary">{{ biliSummary }}</strong>
          <span v-if="biliNotes.length" class="hint">{{ biliNotes.join(' · ') }}</span>
        </p>
        <p v-if="biliNotice" class="notice" role="status" data-test="manage-bili-notice">
          {{ biliNotice }}
        </p>
        <p
          v-if="!bili.targets_editable"
          class="notice"
          role="status"
          data-test="manage-bili-readonly"
        >
          BILI_TARGETS 由进程环境管理，面板只读；请修改部署环境变量。
        </p>

        <div class="subsection">
          <h3>接收目标 <span class="hint">修改后需重启机器人生效</span></h3>
          <p class="hint">
            只有列表中的会话会检查并投递；机器人 QQ 必须与实际发送账号一致。
            <router-link :to="{ name: 'status' }">前往运行状态重启</router-link>
          </p>
          <div class="inline-form">
            <AppField id="manage-bili-bot" label="机器人 QQ">
              <input
                id="manage-bili-bot"
                v-model="biliForm.bot"
                inputmode="numeric"
                placeholder="机器人 QQ"
                :disabled="!bili.targets_editable"
                data-test="manage-bili-target-bot"
              />
            </AppField>
            <div class="field">
              <span>目标类型</span>
              <Listbox
                v-model="biliForm.kind"
                :options="KIND_OPTIONS"
                label="目标类型"
                :disabled="!bili.targets_editable"
                data-test="manage-bili-target-kind"
              />
            </div>
            <AppField id="manage-bili-target" label="群号 / QQ 号">
              <input
                id="manage-bili-target"
                v-model="biliForm.target"
                inputmode="numeric"
                placeholder="群号 / QQ号"
                :disabled="!bili.targets_editable"
                data-test="manage-bili-target-id"
              />
            </AppField>
            <div class="inline-actions">
              <AppButton
                variant="primary"
                :disabled="biliBusy || !bili.targets_editable"
                data-test="manage-bili-target-add"
                @click="addBiliTarget"
              >
                添加目标
              </AppButton>
            </div>
          </div>
          <ul v-if="bili.targets.length" class="rows list-reset" data-test="manage-bili-target-list">
            <li
              v-for="value in bili.targets"
              :key="value"
              class="row"
              data-test="manage-bili-target-row"
            >
              <div class="row-main">
                <strong>{{ biliTargetLabel(value) }}</strong>
              </div>
              <AppButton
                v-if="bili.targets_editable"
                size="sm"
                variant="ghost"
                :disabled="biliBusy"
                data-test="manage-bili-target-remove"
                @click="removeBiliTarget(value)"
              >
                移除
              </AppButton>
            </li>
          </ul>
          <p v-else class="hint" data-test="manage-bili-target-empty">
            尚未配置接收目标；添加后重启机器人。
          </p>
        </div>

        <div class="subsection">
          <h3>会话与投递诊断</h3>
          <p v-if="!bili.available" class="notice" data-test="manage-bili-unavailable">
            {{ bili.reason || '订阅状态暂不可用。' }}
          </p>
          <p v-else-if="!bili.sessions.length" class="hint">
            当前没有任何订阅。主人可在群聊或私聊发送 .b站订阅 &lt;UID&gt; 添加。
          </p>
          <template v-else>
            <article
              v-for="session in bili.sessions"
              :key="`${session.bot}:${session.kind}:${session.target}`"
              class="session"
              data-test="manage-bili-session"
            >
              <header class="row session-head">
                <div class="row-main">
                  <strong>{{ kindLabel(session.kind) }} {{ session.target }}</strong>
                  <small>机器人 {{ session.bot || '—' }} · {{ deliveryText(session.deliveries) }}</small>
                </div>
              </header>
              <p
                v-if="session.target_allowed === false"
                class="notice error"
                role="alert"
              >
                ⚠ 当前不在 BILI_TARGETS 接收目标里，这条会话不会检查或投递。
              </p>
              <ul class="rows list-reset">
                <li
                  v-for="sub in session.subscriptions"
                  :key="sub.uid"
                  class="row"
                  data-test="manage-bili-sub"
                >
                  <div class="row-main">
                    <strong>{{ sub.name || '（未取到昵称）' }} <span class="hint">UID {{ sub.uid }}</span></strong>
                    <small>
                      订阅于 {{ formatEpoch(sub.subscribed_at) }} · 最近检查
                      {{ formatEpoch(sub.last_check) }} · {{ deliveryText(sub.deliveries) }}
                    </small>
                    <small v-if="subscriptionProblem(sub)" class="failure">
                      ⚠ {{ subscriptionProblem(sub) }}
                    </small>
                  </div>
                </li>
              </ul>
            </article>
          </template>
        </div>
      </template>
    </SectionCard>

    <SectionCard
      title="灾害预警"
      description="配置气象、台风、海啸与免鉴权地震附加；令牌只保存在机器人数据目录，面板不回显明文。"
      icon="⚠"
      data-test="manage-disaster"
    >
      <template #actions>
        <AppButton size="sm" :disabled="disasterLoading" @click="loadDisaster">重新加载</AppButton>
      </template>

      <p v-if="disasterError" class="notice error" role="alert" data-test="manage-disaster-error">
        {{ disasterError }}
      </p>
      <p v-if="disasterLoading" class="hint" data-test="manage-disaster-loading">正在读取灾害预警配置…</p>

      <template v-else-if="disasterLoaded">
        <div class="switch-row">
          <AppSwitch v-model="disaster.enabled" label="总开关" data-test="manage-disaster-enabled" />
          <AppSwitch
            v-model="disaster.quakeEnabled"
            label="地震附加（免鉴权 Wolfx / P2P / PancakesAPI）"
            data-test="manage-disaster-quake-enabled"
          />
        </div>

        <div class="subsection">
          <h3>数据源</h3>
          <p class="hint">Jian 负责中国气象预警与中国海啸，EQSC 负责台风。FAN Studio 已宣布 2026-12-31 停服，不作为长期依赖。</p>
          <div class="switch-row">
            <AppSwitch v-model="disaster.jianEnabled" label="Jian 启用" data-test="manage-disaster-jian-enabled" />
          </div>
          <div class="form-grid">
            <AppField
              id="manage-disaster-jian-token"
              label="Jian 长期令牌"
              :hint="disaster.jianConfigured ? '已配置；留空保持现有令牌' : '未配置'"
            >
              <input
                id="manage-disaster-jian-token"
                v-model="disaster.jianToken"
                type="password"
                autocomplete="new-password"
                placeholder="留空保持现有令牌"
                data-test="manage-disaster-jian-token"
              />
            </AppField>
            <AppField id="manage-disaster-jian-expiry" label="Jian 令牌到期日">
              <input
                id="manage-disaster-jian-expiry"
                v-model="disaster.jianExpiry"
                type="date"
                data-test="manage-disaster-jian-expiry"
              />
            </AppField>
          </div>
          <AppSwitch
            v-model="disaster.jianClear"
            label="清除已保存的 Jian 令牌"
            data-test="manage-disaster-jian-clear"
          />
          <div class="switch-row">
            <AppSwitch v-model="disaster.eqscEnabled" label="EQSC 启用" data-test="manage-disaster-eqsc-enabled" />
          </div>
          <div class="form-grid">
            <AppField
              id="manage-disaster-eqsc-token"
              label="EQSC 刷新令牌（ARh. 开头）"
              :hint="disaster.eqscConfigured ? '已配置；留空保持现有令牌' : '未配置'"
            >
              <input
                id="manage-disaster-eqsc-token"
                v-model="disaster.eqscToken"
                type="password"
                autocomplete="new-password"
                placeholder="ARh...，留空保持现有令牌"
                data-test="manage-disaster-eqsc-token"
              />
            </AppField>
            <AppField id="manage-disaster-eqsc-expiry" label="EQSC 令牌到期日">
              <input
                id="manage-disaster-eqsc-expiry"
                v-model="disaster.eqscExpiry"
                type="date"
                data-test="manage-disaster-eqsc-expiry"
              />
            </AppField>
            <AppField id="manage-disaster-eqsc-poll" label="EQSC 轮询间隔（秒）" hint="30 到 600 秒。">
              <input
                id="manage-disaster-eqsc-poll"
                v-model="disaster.eqscPoll"
                type="number"
                min="30"
                max="600"
                step="10"
                data-test="manage-disaster-eqsc-poll"
              />
            </AppField>
          </div>
          <AppSwitch
            v-model="disaster.eqscClear"
            label="清除已保存的 EQSC 令牌"
            data-test="manage-disaster-eqsc-clear"
          />
        </div>

        <div class="subsection">
          <h3>远程 Playwright</h3>
          <p class="hint">机器人只发渲染请求；容器由 compose 单独起。失败会自动回退文字。</p>
          <div class="switch-row">
            <AppSwitch v-model="disaster.renderEnabled" label="启用远程渲染" data-test="manage-disaster-render-enabled" />
          </div>
          <div class="form-grid">
            <AppField
              id="manage-disaster-render-url"
              label="统一服务地址"
              hint="来自灾害预警配置，只读展示；实际渲染使用统一渲染服务。"
            >
              <input
                id="manage-disaster-render-url"
                :value="disaster.renderUrl || '未配置'"
                readonly
                data-test="manage-disaster-render-url"
              />
            </AppField>
            <AppField id="manage-disaster-render-timeout" label="超时（秒）" hint="1 到 120 秒。">
              <input
                id="manage-disaster-render-timeout"
                v-model="disaster.renderTimeout"
                type="number"
                min="1"
                max="120"
                data-test="manage-disaster-render-timeout"
              />
            </AppField>
          </div>
          <div class="form-actions">
            <AppButton :disabled="renderBusy" data-test="manage-disaster-render-check" @click="checkRender">
              {{ renderBusy ? '检查中…' : '检查渲染服务' }}
            </AppButton>
            <span class="hint" role="status" data-test="manage-disaster-render-status">
              {{ renderStatus || '未检查' }}
            </span>
          </div>
          <p v-if="renderError" class="notice error" role="alert" data-test="manage-disaster-render-error">
            {{ renderError }}
          </p>
        </div>

        <div class="subsection">
          <h3>本地过滤</h3>
          <p class="hint">气象按省、市和区县名称筛选；台风按本地经纬度算距离；海啸按等级。仅筛选气象地区时无需经纬度。</p>
          <div class="switch-row">
            <AppSwitch v-model="disaster.localEnabled" label="启用本地过滤" data-test="manage-disaster-local-enabled" />
          </div>
          <AppField
            id="manage-disaster-province"
            label="省份（可填多个）"
            hint="用逗号、顿号或换行分隔，任一省份匹配即可；留空不限省份，最多 600 个字符。"
          >
            <textarea
              id="manage-disaster-province"
              v-model="disaster.province"
              rows="3"
              maxlength="600"
              placeholder="如：浙江省、江苏省、海南省"
              data-test="manage-disaster-province"
            />
          </AppField>
          <AppField
            id="manage-disaster-city"
            label="城市 / 区县"
            hint="可填多个城市或完整区县名称，用逗号、顿号或分号分隔；留空不限城市和区县。"
          >
            <textarea
              id="manage-disaster-city"
              v-model="disaster.city"
              rows="3"
              maxlength="600"
              placeholder="如：浙江省杭州市滨江区、浙江省杭州市上城区"
              data-test="manage-disaster-city"
            />
          </AppField>
          <div class="form-grid">
            <AppField id="manage-disaster-latitude" label="纬度">
              <input
                id="manage-disaster-latitude"
                v-model="disaster.latitude"
                type="number"
                min="-90"
                max="90"
                step="0.0001"
                data-test="manage-disaster-latitude"
              />
            </AppField>
            <AppField id="manage-disaster-longitude" label="经度">
              <input
                id="manage-disaster-longitude"
                v-model="disaster.longitude"
                type="number"
                min="-180"
                max="180"
                step="0.0001"
                data-test="manage-disaster-longitude"
              />
            </AppField>
          </div>
        </div>

        <div class="subsection">
          <h3>推送</h3>
          <p class="hint">V1 只推一个运维群 + 主人私聊；留空表示不推该目标。</p>
          <div class="switch-row">
            <AppSwitch v-model="disaster.pushEnabled" label="启用灾害推送" data-test="manage-disaster-push-enabled" />
          </div>
          <div class="form-grid">
            <AppField id="manage-disaster-group-id" label="运维群号" hint="5 到 12 位数字；留空不推群。">
              <input
                id="manage-disaster-group-id"
                v-model="disaster.groupId"
                inputmode="numeric"
                placeholder="群号，留空不推群"
                data-test="manage-disaster-group-id"
              />
            </AppField>
            <AppField id="manage-disaster-owner-id" label="主人 QQ" hint="5 到 12 位数字；留空不推私聊。">
              <input
                id="manage-disaster-owner-id"
                v-model="disaster.ownerId"
                inputmode="numeric"
                placeholder="QQ 号，留空不推私聊"
                data-test="manage-disaster-owner-id"
              />
            </AppField>
          </div>
        </div>

        <div class="subsection">
          <h3>过滤阈值</h3>
          <div class="form-grid">
            <div class="field">
              <span>气象最低颜色</span>
              <Listbox
                v-model="disaster.weatherColor"
                :options="weatherColorOptions"
                label="气象最低颜色"
                data-test="manage-disaster-weather-color"
              />
            </div>
            <AppField id="manage-disaster-typhoon-distance" label="台风最大距离（km）" hint="0 到 5000。">
              <input
                id="manage-disaster-typhoon-distance"
                v-model="disaster.typhoonDistance"
                type="number"
                min="0"
                max="5000"
                step="50"
                data-test="manage-disaster-typhoon-distance"
              />
            </AppField>
            <div class="field">
              <span>海啸最低等级</span>
              <Listbox
                v-model="disaster.tsunamiLevel"
                :options="tsunamiLevelOptions"
                label="海啸最低等级"
                data-test="manage-disaster-tsunami-level"
              />
            </div>
            <AppField id="manage-disaster-earthquake-mag" label="地震最小震级" hint="0 到 10。">
              <input
                id="manage-disaster-earthquake-mag"
                v-model="disaster.earthquakeMag"
                type="number"
                min="0"
                max="10"
                step="0.1"
                data-test="manage-disaster-earthquake-mag"
              />
            </AppField>
            <AppField id="manage-disaster-earthquake-distance" label="地震最大距离（km，0=不限）" hint="0 到 5000。">
              <input
                id="manage-disaster-earthquake-distance"
                v-model="disaster.earthquakeDistance"
                type="number"
                min="0"
                max="5000"
                step="50"
                data-test="manage-disaster-earthquake-distance"
              />
            </AppField>
          </div>
        </div>

        <div class="form-actions">
          <AppButton
            variant="primary"
            :disabled="disasterBusy"
            data-test="manage-disaster-save"
            @click="saveDisaster"
          >
            {{ disasterBusy ? '保存中…' : '保存灾害预警配置' }}
          </AppButton>
          <span class="hint" role="status" data-test="manage-disaster-state">{{ disasterNotice }}</span>
        </div>
        <p class="hint">保存到机器人数据目录；令牌不会回显。配置保存后由机器人侧读取。</p>

        <div class="subsection">
          <h3>事件历史</h3>
          <p class="hint">最近处理过的事件与 24h/7d 计数；保留 30 天，训练/取消报标 ignored，不推送。</p>
          <div class="form-actions">
            <AppButton :disabled="historyLoading" data-test="manage-disaster-history-refresh" @click="loadHistory">
              {{ historyLoading ? '加载中…' : '刷新历史' }}
            </AppButton>
            <span class="hint" role="status" data-test="manage-disaster-history-state">
              {{ historyStatsText || '未加载' }}
            </span>
          </div>
          <p v-if="historyError" class="notice error" role="alert" data-test="manage-disaster-history-error">
            {{ historyError }}
          </p>
          <ul v-if="historyEvents.length" class="rows list-reset" data-test="manage-disaster-history-list">
            <li
              v-for="event in historyEvents"
              :key="event.event_key"
              class="row"
              data-test="manage-disaster-history-row"
            >
              <div class="row-main">
                <strong>[{{ event.kind }}] {{ event.title || event.event_key }}</strong>
                <small>
                  {{ event.status }} · {{ event.place || '—' }} ·
                  {{ formatEpoch(event.last_seen) }} · 推送 {{ event.push_ok }}/{{ event.pushes }}
                  <template v-if="event.push_fail"> · 失败 {{ event.push_fail }}</template>
                </small>
              </div>
            </li>
          </ul>
          <p v-else-if="!historyLoading && !historyError" class="hint" data-test="manage-disaster-history-empty">
            还没有事件记录。
          </p>
        </div>
      </template>
    </SectionCard>
  </section>
</template>

<style scoped>
.subscriptions-manage {
  display: grid;
  gap: var(--gap-card);
}

.lead {
  margin: 0;
  color: var(--text-6);
  font-size: var(--fs-13);
}

.subsection {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--line-soft);
}

.subsection h3 {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0 0 6px;
}

.switch-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 20px;
  margin: 10px 0;
}

.inline-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  align-items: end;
  gap: 10px;
  margin: 10px 0;
}

.inline-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.rows {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
  padding: 9px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.row-main {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.row-main strong,
.row-main small {
  overflow-wrap: anywhere;
}

.row-main small {
  color: var(--text-8);
  font-size: var(--fs-12);
}

.row-main small.failure {
  color: var(--danger);
}

.session {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--surface-2);
}

.session-head {
  padding: 0 0 8px;
  border: 0;
  border-bottom: 1px solid var(--line-soft);
  border-radius: 0;
  background: transparent;
}

.status-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 12px;
  margin: 0;
  overflow-wrap: anywhere;
}

.notice {
  margin: 10px 0;
}

.failure {
  color: var(--danger);
}

@media (max-width: 640px) {
  .inline-form {
    grid-template-columns: 1fr;
  }

  .row {
    align-items: flex-start;
  }
}
</style>
