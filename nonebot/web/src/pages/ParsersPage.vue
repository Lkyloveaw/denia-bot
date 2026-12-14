<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../api/useApi'
import { useSessionStore } from '../stores/session'
import { useToast } from '../composables/useToast'
import AppButton from '../components/ui/AppButton.vue'
import AppField from '../components/ui/AppField.vue'
import AppSwitch from '../components/ui/AppSwitch.vue'
import Dropzone from '../components/ui/Dropzone.vue'
import Listbox from '../components/ui/Listbox.vue'
import SectionCard from '../components/ui/SectionCard.vue'
import StatusDot from '../components/ui/StatusDot.vue'
import type { ListboxOption } from '../components/ui/types'

const MAX_COOKIE_BYTES = 32 * 1024

const api = useApi()
const session = useSessionStore()
const toast = useToast()

type PlatformSpec = {
  label: string
  hasCookies: boolean
  hasProxy: boolean
}

type PlatformView = PlatformSpec & {
  key: string
  enabled: boolean
  cookieConfigured: boolean
  tokenConfigured: boolean
  useProxy: boolean
}

type ParserConfig = {
  version: string
  templates: Record<string, PlatformSpec>
  values: Record<string, Record<string, unknown>>
  secrets: Record<string, boolean>
  enabledCount: number
  totalCount: number
}

type DetectCandidate = {
  platform: string
  label: string
  matchedRows: number
  matchedDomains: string[]
}

type Detection = {
  status: 'detected' | 'ambiguous' | 'unknown'
  platform: string
  label: string
  matchedRows: number
  totalRows: number
  matchedDomains: string[]
  expiredRows: number
  alternatives: DetectCandidate[]
  message: string
}

type ProxyRule = {
  priority: number
  source: string
  supported: boolean
  detail: string
}

type ProxyPlatform = {
  useProxy: boolean
  proxyConfigured: boolean
  proxyValid: boolean | null
  proxyMasked: string
  effective: 'proxy' | 'direct'
  effectivePriority: number
  source: string
  reason: string
}

type ProxyModel = {
  version: string
  general: { configured: boolean; valid: boolean | null; scheme: string; masked: string }
  platformProxySupported: boolean
  rules: ProxyRule[]
  platforms: Record<string, ProxyPlatform>
}

type OAuthStatus = {
  supported: boolean
  configured: boolean
  providers: string[]
  methods: string[]
  reason: string
}

type XhsPhase = 'idle' | 'starting' | 'waiting' | 'scanned' | 'ready' | 'saving' | 'expired' | 'error'

const config = ref<ParserConfig | null>(null)
const loading = ref(true)
const loadError = ref('')
const selectedPlatform = ref('')

const cookieText = ref('')
const pendingFileName = ref('')
const detecting = ref(false)
const detectError = ref('')
const detection = ref<Detection | null>(null)
const choiceConfirmed = ref(true)
const importing = ref(false)
const importMessage = ref('')
const importError = ref('')

const oauth = ref<OAuthStatus | null>(null)
const oauthError = ref('')

const proxy = ref<ProxyModel | null>(null)
const proxyLoading = ref(false)
const proxyError = ref('')
const proxyMessage = ref('')
const proxySaving = ref(false)
const proxyUrl = ref('')
const clearProxy = ref(false)
const proxyDraft = ref<Record<string, boolean>>({})
const platformProxyUrlDraft = ref<Record<string, string>>({})
const platformProxyClearDraft = ref<Record<string, boolean>>({})

const biliImage = ref('')
const biliStatus = ref('')
const biliError = ref('')
const biliBusy = ref(false)
const biliPolling = ref(false)
const biliPasteText = ref('')
const biliPasteBusy = ref(false)
const biliPasteError = ref('')
const biliPasteStatus = ref('')
let biliTimer: number | null = null
let biliUrl = ''

const xhsId = ref('')
const xhsPhase = ref<XhsPhase>('idle')
const xhsQr = ref('')
const xhsStatus = ref('')
const xhsError = ref('')
const xhsBusy = ref(false)
const xhsSaving = ref(false)
const xhsPasteText = ref('')
const xhsPasteBusy = ref(false)
const xhsPasteError = ref('')
const xhsPasteStatus = ref('')
let xhsTimer: number | null = null
let xhsGeneration = 0

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function textOf(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function parseParserConfig(value: unknown): ParserConfig {
  if (!isRecord(value)) throw new Error('解析器配置格式无效')
  const schema = isRecord(value.schema) ? value.schema : {}
  const templateRoot = isRecord(schema.parsers_template) ? schema.parsers_template : {}
  const rawTemplates = isRecord(templateRoot.templates) ? templateRoot.templates : {}
  const templates: Record<string, PlatformSpec> = {}
  for (const [key, raw] of Object.entries(rawTemplates)) {
    const spec = isRecord(raw) ? raw : {}
    const items = isRecord(spec.items) ? spec.items : {}
    templates[key] = {
      label: textOf(spec.name, key).replace(/解析器$/, '').trim() || key,
      hasCookies: 'cookies' in items,
      hasProxy: 'use_proxy' in items,
    }
  }
  if (!Object.keys(templates).length) throw new Error('解析器配置中没有平台模板')
  const valuesRoot = isRecord(value.platforms) ? value.platforms : {}
  const values: Record<string, Record<string, unknown>> = {}
  for (const [key, raw] of Object.entries(valuesRoot)) {
    if (isRecord(raw)) values[key] = raw
  }
  const secretsRoot = isRecord(value.secrets) ? value.secrets : {}
  const secrets: Record<string, boolean> = {}
  for (const [key, raw] of Object.entries(secretsRoot)) {
    if (typeof raw === 'boolean') secrets[key] = raw
  }
  const summary = isRecord(value.summary) ? value.summary : {}
  return {
    version: textOf(value.version),
    templates,
    values,
    secrets,
    enabledCount: typeof summary.enabled === 'number' ? summary.enabled : 0,
    totalCount:
      typeof summary.total === 'number' ? summary.total : Object.keys(templates).length,
  }
}

function parseCandidate(value: unknown): DetectCandidate | null {
  if (!isRecord(value)) return null
  const platform = textOf(value.platform)
  if (!platform) return null
  return {
    platform,
    label: textOf(value.label, platform),
    matchedRows: typeof value.matched_rows === 'number' ? value.matched_rows : 0,
    matchedDomains: stringList(value.matched_domains),
  }
}

function parseDetection(value: unknown): Detection {
  if (!isRecord(value)) throw new Error('平台识别结果格式无效')
  const status = textOf(value.status)
  return {
    status: status === 'detected' || status === 'ambiguous' ? status : 'unknown',
    platform: textOf(value.platform),
    label: textOf(value.label),
    matchedRows: typeof value.matched_rows === 'number' ? value.matched_rows : 0,
    totalRows: typeof value.total_rows === 'number' ? value.total_rows : 0,
    matchedDomains: stringList(value.matched_domains),
    expiredRows: typeof value.expired_rows === 'number' ? value.expired_rows : 0,
    alternatives: Array.isArray(value.alternatives)
      ? value.alternatives
          .map(parseCandidate)
          .filter((item): item is DetectCandidate => item !== null)
      : [],
    message: textOf(value.message),
  }
}

function parseProxyModel(value: unknown): ProxyModel {
  if (!isRecord(value)) throw new Error('代理配置格式无效')
  const general = isRecord(value.general) ? value.general : {}
  const platformRoot = isRecord(value.platforms) ? value.platforms : {}
  const platforms: Record<string, ProxyPlatform> = {}
  for (const [key, raw] of Object.entries(platformRoot)) {
    if (!isRecord(raw)) continue
    platforms[key] = {
      useProxy: raw.use_proxy === true,
      proxyConfigured: raw.proxy_configured === true,
      proxyValid: typeof raw.proxy_valid === 'boolean' ? raw.proxy_valid : null,
      proxyMasked: textOf(raw.proxy_masked),
      effective: raw.effective === 'proxy' ? 'proxy' : 'direct',
      effectivePriority:
        typeof raw.effective_priority === 'number' ? raw.effective_priority : 3,
      source: textOf(raw.source, raw.effective === 'proxy' ? 'general_proxy' : 'direct'),
      reason: textOf(raw.reason),
    }
  }
  const rules = Array.isArray(value.rules)
    ? value.rules
        .filter(isRecord)
        .map((raw) => ({
          priority: typeof raw.priority === 'number' ? raw.priority : 0,
          source: textOf(raw.source),
          supported: raw.supported === true,
          detail: textOf(raw.detail),
        }))
    : []
  const platformProxy = isRecord(value.platform_proxy) ? value.platform_proxy : {}
  const supported = isRecord(value.supported) ? value.supported : {}
  return {
    version: textOf(value.version),
    general: {
      configured: general.configured === true,
      valid: typeof general.valid === 'boolean' ? general.valid : null,
      scheme: textOf(general.scheme),
      masked: textOf(general.masked),
    },
    platformProxySupported:
      platformProxy.supported === true || supported.platform_proxy === true,
    rules,
    platforms,
  }
}

const platforms = computed<PlatformView[]>(() => {
  const current = config.value
  if (!current) return []
  return Object.entries(current.templates).map(([key, spec]) => {
    const values = current.values[key] ?? {}
    return {
      key,
      ...spec,
      enabled: values.enable === true,
      cookieConfigured: current.secrets[`${key}.cookies`] === true,
      tokenConfigured: current.secrets[`${key}.snowluma_access_token`] === true,
      useProxy: values.use_proxy === true,
    }
  })
})

const cookiePlatforms = computed(() => platforms.value.filter((platform) => platform.hasCookies))

const activePlatform = computed(
  () => platforms.value.find((platform) => platform.key === selectedPlatform.value) ?? null,
)

const importOptions = computed<ListboxOption[]>(() =>
  cookiePlatforms.value.map((platform) => ({
    value: platform.key,
    label: platform.label,
    description: platform.cookieConfigured ? 'Cookie 已配置' : 'Cookie 未配置',
  })),
)

const canImport = computed(
  () =>
    cookieText.value !== '' &&
    choiceConfirmed.value &&
    !detecting.value &&
    !importing.value &&
    activePlatform.value?.hasCookies === true,
)

const proxyPlatformRows = computed(() => {
  const model = proxy.value
  if (!model) return []
  return Object.entries(model.platforms).map(([key, entry]) => ({
    key,
    label: config.value?.templates[key]?.label ?? key,
    ...entry,
  }))
})

const xhsQrSrc = computed(() =>
  xhsQr.value ? `data:image/png;base64,${xhsQr.value}` : '',
)

const xhsActive = computed(() =>
  xhsPhase.value === 'waiting' || xhsPhase.value === 'scanned' || xhsPhase.value === 'ready',
)

const canImportBiliPaste = computed(
  () => biliPasteText.value.trim() !== '' && !biliPasteBusy.value,
)

const canImportXhsPaste = computed(
  () => xhsPasteText.value.trim() !== '' && !xhsPasteBusy.value,
)

const XHS_PHASE_LABELS: Record<XhsPhase, string> = {
  idle: '未开始',
  starting: '正在生成二维码…',
  waiting: '请使用小红书 App 扫描并确认',
  scanned: '已扫码，请在手机上确认',
  ready: '扫码成功，点击“保存扫码结果”；重启机器人后生效',
  saving: '正在保存扫码结果…',
  expired: '二维码已过期，请重新生成',
  error: '扫码登录失败',
}

const xhsStatusText = computed(
  () => xhsError.value || xhsStatus.value || XHS_PHASE_LABELS[xhsPhase.value],
)

function choosePlatform(key: string): void {
  selectedPlatform.value = key
  choiceConfirmed.value = true
}

function onTabKeydown(event: KeyboardEvent, index: number): void {
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
  if (!platforms.value.length) return
  event.preventDefault()
  const delta = event.key === 'ArrowRight' ? 1 : -1
  const next = platforms.value[(index + delta + platforms.value.length) % platforms.value.length]
  if (!next) return
  choosePlatform(next.key)
  window.requestAnimationFrame(() => {
    document.getElementById(`parser-tab-${next.key}`)?.focus()
  })
}

function onDropReject(message: string): void {
  detectError.value = message
}

async function loadParser(silent = false): Promise<void> {
  if (!silent) loading.value = true
  loadError.value = ''
  try {
    config.value = parseParserConfig(await api.get<unknown>('/api/parser'))
    const keys = Object.keys(config.value.templates)
    if (!keys.includes(selectedPlatform.value)) {
      selectedPlatform.value = keys.includes('bilibili') ? 'bilibili' : (keys[0] ?? '')
    }
  } catch (exc) {
    loadError.value = errorText(exc, '解析器配置加载失败')
  } finally {
    if (!silent) loading.value = false
  }
}

async function loadOAuth(): Promise<void> {
  oauthError.value = ''
  try {
    const data = await api.get<unknown>('/api/parser/oauth')
    if (!isRecord(data)) throw new Error('OAuth 状态格式无效')
    oauth.value = {
      supported: data.supported === true,
      configured: data.configured === true,
      providers: stringList(data.providers),
      methods: stringList(data.methods),
      reason: textOf(data.reason, '未配置 OAuth provider'),
    }
  } catch (exc) {
    oauthError.value = errorText(exc, 'OAuth 状态加载失败')
  }
}

function applyProxyModel(model: ProxyModel): void {
  proxy.value = model
  const draft: Record<string, boolean> = {}
  const urlDraft: Record<string, string> = {}
  const clearDraft: Record<string, boolean> = {}
  for (const [key, entry] of Object.entries(model.platforms)) {
    draft[key] = entry.useProxy
    urlDraft[key] = ''
    clearDraft[key] = false
  }
  proxyDraft.value = draft
  platformProxyUrlDraft.value = urlDraft
  platformProxyClearDraft.value = clearDraft
}

async function loadProxy(): Promise<void> {
  proxyLoading.value = true
  proxyError.value = ''
  try {
    applyProxyModel(parseProxyModel(await api.get<unknown>('/api/parser/proxy')))
  } catch (exc) {
    proxyError.value = errorText(exc, '代理配置加载失败')
  } finally {
    proxyLoading.value = false
  }
}

async function reloadAll(): Promise<void> {
  await Promise.all([loadParser(), loadOAuth(), loadProxy()])
}

async function onCookieFiles(files: File[]): Promise<void> {
  if (detecting.value || importing.value) return
  const file = files[0]
  if (!file) return
  detectError.value = ''
  importError.value = ''
  importMessage.value = ''
  detection.value = null
  cookieText.value = ''
  pendingFileName.value = ''
  choiceConfirmed.value = true
  if (file.size > MAX_COOKIE_BYTES) {
    detectError.value = 'cookies.txt 超过 32 KiB，请只导出目标站点的 Cookie'
    return
  }
  detecting.value = true
  try {
    const text = await file.text()
    if (new TextEncoder().encode(text).length > MAX_COOKIE_BYTES) {
      detectError.value = 'cookies.txt 超过 32 KiB，请只导出目标站点的 Cookie'
      return
    }
    cookieText.value = text
    pendingFileName.value = file.name
    const result = parseDetection(await api.post<unknown>('/api/parser/detect', { cookies: text }))
    detection.value = result
    if (result.status === 'detected' && result.platform) {
      selectedPlatform.value = result.platform
      choiceConfirmed.value = true
    } else {
      choiceConfirmed.value = false
    }
  } catch (exc) {
    detectError.value = errorText(exc, '平台识别失败')
    choiceConfirmed.value = false
  } finally {
    detecting.value = false
  }
}

async function importCookies(): Promise<void> {
  const platform = activePlatform.value
  if (!canImport.value || !platform) return
  importing.value = true
  importError.value = ''
  importMessage.value = ''
  try {
    const result =
      platform.key === 'bilibili'
        ? await api.post<unknown>('/api/parser/bilibili/cookies', { cookies: cookieText.value })
        : await api.post<unknown>('/api/parser/cookies', {
            platform: platform.key,
            cookies: cookieText.value,
          })
    const message = isRecord(result) ? textOf(result.message) : ''
    importMessage.value = message || 'Cookie 已导入'
    toast.push(importMessage.value, 'success')
    cookieText.value = ''
    pendingFileName.value = ''
    detection.value = null
    choiceConfirmed.value = true
    await loadParser(true)
    if (loadError.value) {
      importMessage.value = `${importMessage.value}；列表刷新失败：${loadError.value}`
    }
  } catch (exc) {
    importError.value = errorText(exc, 'Cookie 导入失败')
  } finally {
    importing.value = false
  }
}

function stopBiliPolling(): void {
  if (biliTimer !== null) {
    window.clearInterval(biliTimer)
    biliTimer = null
  }
  biliPolling.value = false
}

function clearBiliImage(): void {
  if (biliUrl) {
    URL.revokeObjectURL(biliUrl)
    biliUrl = ''
  }
  biliImage.value = ''
}

function stopBiliQr(): void {
  stopBiliPolling()
  clearBiliImage()
}

async function startBiliQr(): Promise<void> {
  stopBiliQr()
  biliBusy.value = true
  biliError.value = ''
  biliStatus.value = '正在生成二维码…'
  try {
    const response = await fetch('/api/parser/bilibili/qr', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': session.csrf },
    })
    if (!response.ok) {
      let detail = '生成 B 站二维码失败'
      try {
        const data: unknown = await response.json()
        if (isRecord(data)) detail = textOf(data.detail, detail)
      } catch {
        // Keep the generic reason when the error body is not JSON.
      }
      throw new Error(detail)
    }
    const blob = await response.blob()
    clearBiliImage()
    biliUrl = URL.createObjectURL(blob)
    biliImage.value = biliUrl
    biliStatus.value = '请用 B 站 App 扫码；二维码约 2 分钟内有效'
    biliTimer = window.setInterval(() => {
      void pollBiliQr()
    }, 2000)
  } catch (exc) {
    biliError.value = errorText(exc, '生成 B 站二维码失败')
    biliStatus.value = ''
  } finally {
    biliBusy.value = false
  }
}

async function pollBiliQr(): Promise<void> {
  if (biliPolling.value || biliTimer === null) return
  biliPolling.value = true
  try {
    const response = await fetch('/api/parser/bilibili/qr/status', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': session.csrf },
    })
    const raw: unknown = await response.json()
    if (!response.ok) {
      throw new Error(isRecord(raw) ? textOf(raw.detail, '读取二维码状态失败') : '读取二维码状态失败')
    }
    const data = isRecord(raw) ? raw : {}
    const status = textOf(data.status)
    const message = textOf(data.message, status)
    biliStatus.value = message
    biliError.value = ''
    if (status === 'success') {
      stopBiliQr()
      biliStatus.value = message || '登录成功'
      toast.push('B 站登录成功', 'success')
      await loadParser(true)
    } else if (status === 'expired' || status === 'error' || status === 'missing') {
      stopBiliPolling()
      clearBiliImage()
    }
  } catch (exc) {
    biliError.value = errorText(exc, '读取二维码状态失败')
    stopBiliPolling()
  } finally {
    biliPolling.value = false
  }
}

async function importBiliPaste(): Promise<void> {
  if (!canImportBiliPaste.value) return
  const text = biliPasteText.value
  biliPasteError.value = ''
  biliPasteStatus.value = ''
  if (
    text.length > MAX_COOKIE_BYTES ||
    new TextEncoder().encode(text).length > MAX_COOKIE_BYTES
  ) {
    biliPasteError.value = '粘贴内容超过 32 KiB，请只粘贴目标站点的 Cookie 或 JSON'
    return
  }
  biliPasteBusy.value = true
  try {
    const result = await api.post<unknown>('/api/parser/bilibili/cookies', { cookies: text })
    const message = isRecord(result) ? textOf(result.message) : ''
    const credentialWritten = !isRecord(result) || result.credential_written !== false
    biliPasteStatus.value = credentialWritten
      ? `${message || 'B 站 Cookie 已导入'}；登录态已热加载，无需重启机器人。`
      : `${message || 'B 站 Cookie 已导入'}；登录态文件写入失败，请检查后重试。`
    toast.push('B 站 Cookie 已导入', 'success')
    biliPasteText.value = ''
    await loadParser(true)
    if (loadError.value) {
      biliPasteStatus.value = `${biliPasteStatus.value} 列表刷新失败：${loadError.value}`
    }
  } catch (exc) {
    biliPasteError.value = errorText(exc, 'B 站 Cookie 导入失败')
  } finally {
    biliPasteBusy.value = false
  }
}

async function importXhsPaste(): Promise<void> {
  if (!canImportXhsPaste.value) return
  const text = xhsPasteText.value
  xhsPasteError.value = ''
  xhsPasteStatus.value = ''
  if (
    text.length > MAX_COOKIE_BYTES ||
    new TextEncoder().encode(text).length > MAX_COOKIE_BYTES
  ) {
    xhsPasteError.value = '粘贴内容超过 32 KiB，请只粘贴小红书 Cookie 请求头或 cookies.txt'
    return
  }
  xhsPasteBusy.value = true
  try {
    const result = await api.post<unknown>('/api/parser/cookies', {
      platform: 'xhs',
      cookies: text,
    })
    const message = isRecord(result) ? textOf(result.message) : ''
    const fileWritten = !isRecord(result) || result.file_written !== false
    xhsPasteStatus.value = fileWritten
      ? `${message || '小红书 Cookie 已导入'}；登录态已热加载，无需重启机器人。`
      : `${message || '小红书 Cookie 已导入'}；Cookie 文件写入失败，请检查后重试。`
    toast.push('小红书 Cookie 已导入', 'success')
    xhsPasteText.value = ''
    await loadParser(true)
    if (loadError.value) {
      xhsPasteStatus.value = `${xhsPasteStatus.value} 列表刷新失败：${loadError.value}`
    }
  } catch (exc) {
    xhsPasteError.value = errorText(exc, '小红书 Cookie 导入失败')
  } finally {
    xhsPasteBusy.value = false
  }
}

function stopXhsPolling(): void {
  if (xhsTimer !== null) {
    window.clearTimeout(xhsTimer)
    xhsTimer = null
  }
}

function resetXhs(): void {
  xhsGeneration += 1
  stopXhsPolling()
  xhsId.value = ''
  xhsQr.value = ''
  xhsPhase.value = 'idle'
  xhsStatus.value = ''
  xhsError.value = ''
}

async function startXhsQr(): Promise<void> {
  xhsGeneration += 1
  const generation = xhsGeneration
  stopXhsPolling()
  const previousId = xhsId.value
  if (previousId) {
    try {
      await api.post('/api/parser/xhs-login/cancel', { id: previousId })
    } catch {
      // An expired session is fine; start will create a fresh one.
    }
    if (generation !== xhsGeneration) return
  }
  xhsId.value = ''
  xhsQr.value = ''
  xhsError.value = ''
  xhsStatus.value = '正在生成二维码…'
  xhsPhase.value = 'starting'
  xhsBusy.value = true
  try {
    const data = await api.post<unknown>('/api/parser/xhs-login/start', {})
    if (generation !== xhsGeneration) return
    if (
      !isRecord(data) ||
      typeof data.id !== 'string' ||
      typeof data.qr_png !== 'string'
    ) {
      throw new Error('扫码会话格式无效')
    }
    xhsId.value = data.id
    xhsQr.value = data.qr_png
    xhsPhase.value = 'waiting'
    xhsStatus.value = '请使用小红书 App 扫描并确认'
    xhsTimer = window.setTimeout(() => {
      void pollXhs(generation)
    }, 2000)
  } catch (exc) {
    if (generation !== xhsGeneration) return
    xhsPhase.value = 'error'
    xhsStatus.value = ''
    xhsError.value = errorText(exc, '生成小红书二维码失败')
  } finally {
    if (generation === xhsGeneration) xhsBusy.value = false
  }
}

async function pollXhs(generation: number): Promise<void> {
  if (generation !== xhsGeneration) return
  xhsTimer = null
  try {
    const data = await api.post<unknown>('/api/parser/xhs-login/status', { id: xhsId.value })
    if (generation !== xhsGeneration) return
    if (!isRecord(data)) throw new Error('扫码状态格式无效')
    const phase = textOf(data.status)
    if (phase === 'waiting' || phase === 'scanned') {
      xhsPhase.value = phase
      xhsStatus.value = phase === 'scanned' ? '已扫码，请在手机上确认' : '等待扫码…'
      xhsTimer = window.setTimeout(() => {
        void pollXhs(generation)
      }, 2000)
      return
    }
    if (phase === 'ready') {
      xhsPhase.value = 'ready'
      xhsStatus.value = '扫码成功，点击“保存扫码结果”；重启机器人后生效'
      return
    }
    if (phase === 'expired') {
      xhsPhase.value = 'expired'
      xhsStatus.value = '二维码已过期，请重新生成'
      xhsQr.value = ''
      return
    }
    const code = textOf(data.code)
    xhsPhase.value = 'error'
    xhsStatus.value = ''
    xhsError.value =
      code === 'risk_control'
        ? '小红书风控要求额外验证，请稍后重试或手动导入 Cookie'
        : code === 'invalid_cookie'
          ? '登录成功但未取得有效 Cookie，请重新扫码'
          : '登录失败，请稍后重试或手动导入 Cookie'
  } catch (exc) {
    if (generation !== xhsGeneration) return
    xhsPhase.value = 'error'
    xhsError.value = errorText(exc, '扫码状态读取失败')
  }
}

async function cancelXhsQr(): Promise<void> {
  const id = xhsId.value
  xhsGeneration += 1
  stopXhsPolling()
  if (id) {
    try {
      await api.post('/api/parser/xhs-login/cancel', { id })
    } catch (exc) {
      xhsError.value = errorText(exc, '取消扫码失败')
    }
  }
  resetXhs()
}

async function saveXhsQr(): Promise<void> {
  if (!xhsId.value || xhsPhase.value !== 'ready' || !config.value) return
  xhsSaving.value = true
  xhsPhase.value = 'saving'
  xhsError.value = ''
  xhsStatus.value = '正在保存扫码结果…'
  try {
    const result = await api.post<unknown>('/api/parser', {
      version: config.value.version,
      general: {},
      platforms: {},
      clear_secrets: [],
      xhs_login_id: xhsId.value,
    })
    const cleanupPending = isRecord(result) && result.qr_cleanup_pending === true
    resetXhs()
    xhsStatus.value = cleanupPending
      ? '已保存；重启机器人后生效；扫码会话将自动清理'
      : '已保存；重启机器人后生效'
    toast.push('小红书扫码结果已保存', 'success')
    await loadParser(true)
  } catch (exc) {
    xhsPhase.value = 'ready'
    xhsStatus.value = ''
    xhsError.value = errorText(exc, '扫码结果保存失败')
  } finally {
    xhsSaving.value = false
  }
}

function setProxyDraft(key: string, value: boolean): void {
  proxyDraft.value = { ...proxyDraft.value, [key]: value }
}

function setProxyPlatformUrl(key: string, event: Event): void {
  const value = event.target instanceof HTMLInputElement ? event.target.value : ''
  platformProxyUrlDraft.value = { ...platformProxyUrlDraft.value, [key]: value }
}

function setProxyPlatformClear(key: string, value: boolean): void {
  platformProxyClearDraft.value = { ...platformProxyClearDraft.value, [key]: value }
}

function proxyPlatformLabel(key: string): string {
  return config.value?.templates[key]?.label ?? key
}

function setClearProxy(value: boolean): void {
  clearProxy.value = value
}

async function saveProxy(): Promise<void> {
  const model = proxy.value
  if (!model || proxySaving.value) return
  proxyError.value = ''
  proxyMessage.value = ''
  const url = proxyUrl.value.trim()
  if (clearProxy.value && url) {
    proxyError.value = '不能同时填写新代理地址和清除代理'
    return
  }
  const useProxy: Record<string, boolean> = {}
  for (const [key, entry] of Object.entries(model.platforms)) {
    const draft = proxyDraft.value[key] === true
    if (draft !== entry.useProxy) useProxy[key] = draft
  }
  const platformProxy: Record<string, { proxy?: string; clear?: boolean }> = {}
  for (const key of Object.keys(model.platforms)) {
    const url = (platformProxyUrlDraft.value[key] ?? '').trim()
    const clear = platformProxyClearDraft.value[key] === true
    if (clear && url) {
      proxyError.value = `${proxyPlatformLabel(key)}：不能同时填写平台代理地址和清除平台代理`
      return
    }
    if (url) platformProxy[key] = { proxy: url }
    else if (clear) platformProxy[key] = { clear: true }
  }
  const body: Record<string, unknown> = { version: model.version }
  if (url) body.proxy = url
  if (clearProxy.value) body.clear_proxy = true
  if (Object.keys(useProxy).length) body.use_proxy = useProxy
  if (Object.keys(platformProxy).length) body.platform_proxy = platformProxy
  if (
    !url &&
    !clearProxy.value &&
    !Object.keys(useProxy).length &&
    !Object.keys(platformProxy).length
  ) {
    proxyMessage.value = '没有需要保存的代理修改'
    return
  }
  proxySaving.value = true
  try {
    const result = await api.post<unknown>('/api/parser/proxy', body)
    if (isRecord(result) && isRecord(result.proxy)) {
      applyProxyModel(parseProxyModel(result.proxy))
    } else {
      await loadProxy()
    }
    proxyUrl.value = ''
    clearProxy.value = false
    proxyMessage.value = '代理设置已保存；重启机器人生效。'
    toast.push('代理设置已保存', 'success')
    await loadParser(true)
  } catch (exc) {
    proxyError.value = errorText(exc, '代理设置保存失败')
  } finally {
    proxySaving.value = false
  }
}

function ruleLabel(source: string): string {
  if (source === 'platform_proxy') return '平台独立代理（最高优先级）'
  if (source === 'general_proxy') return '通用代理（平台 use_proxy 开启时）'
  if (source === 'direct') return '直连（兜底）'
  return source
}

function methodLabel(method: string): string {
  if (method === 'qrcode') return '扫码登录'
  if (method === 'cookies') return 'cookies.txt 导入'
  if (method === 'oauth') return 'OAuth'
  return method
}

onMounted(async () => {
  await reloadAll()
})

onBeforeUnmount(() => {
  stopBiliQr()
  stopXhsPolling()
})
</script>

<template>
  <div class="parsers-page" data-test="parsers-page">
    <p v-if="loadError && !config" class="notice error" role="alert" data-test="parser-load-error">
      {{ loadError }}
      <AppButton size="sm" @click="loadParser()">重试</AppButton>
    </p>
    <p v-else-if="loading && !config" class="notice" role="status">正在加载解析器配置…</p>

    <template v-else>
      <p v-if="loadError" class="notice error" role="alert" data-test="parser-refresh-error">
        {{ loadError }}
        <AppButton size="sm" @click="loadParser()">重试</AppButton>
      </p>
      <SectionCard
        title="平台与凭据"
        :description="`${platforms.length} 个平台，${config?.enabledCount ?? 0} 个已启用；凭据只显示已配置/未配置。`"
        icon="↗"
      >
        <template #actions>
          <div class="head-actions">
            <router-link class="btn sm" to="/parsers/settings" data-test="parser-settings-link">
              完整设置
            </router-link>
            <AppButton size="sm" :disabled="loading" data-test="parser-reload" @click="reloadAll">
              刷新
            </AppButton>
          </div>
        </template>

        <div class="tabs" role="tablist" aria-label="解析平台">
          <button
            v-for="(platform, index) in platforms"
            :id="`parser-tab-${platform.key}`"
            :key="platform.key"
            type="button"
            class="tab"
            role="tab"
            :aria-selected="selectedPlatform === platform.key"
            :data-test="`parser-tab-${platform.key}`"
            @click="choosePlatform(platform.key)"
            @keydown="onTabKeydown($event, index)"
          >
            {{ platform.label }}
            <span v-if="platform.cookieConfigured" class="tab-dot" aria-label="Cookie 已配置">●</span>
          </button>
        </div>

        <div
          v-if="activePlatform"
          class="platform-panel"
          role="tabpanel"
          :aria-labelledby="`parser-tab-${activePlatform.key}`"
          data-test="parser-credential-status"
        >
          <div class="status-row">
            <StatusDot
              :tone="activePlatform.enabled ? 'good' : 'unknown'"
              :label="activePlatform.enabled ? '平台已启用' : '平台未启用'"
            />
            <StatusDot
              :tone="activePlatform.cookieConfigured ? 'good' : 'warn'"
              :label="activePlatform.cookieConfigured ? 'Cookie 已配置' : 'Cookie 未配置'"
            />
            <span v-if="activePlatform.tokenConfigured" class="badge ok">访问令牌已配置</span>
            <span class="badge" :class="activePlatform.useProxy ? 'warn' : ''">
              {{ activePlatform.useProxy ? '已启用代理' : '直连' }}
            </span>
          </div>
          <p class="text-hint">
            面板不会回显 Cookie、Token 或代理地址。cookies.txt 与 B 站登录态文件写入后自动热加载，无需重启；代理、平台启用开关与小红书扫码结果保存后需重启机器人。
            {{ activePlatform.hasCookies ? '' : '该平台不支持 Cookie 导入。' }}
          </p>
        </div>
      </SectionCard>

      <SectionCard
        title="Cookie 导入"
        description="拖入浏览器导出的 cookies.txt；先用域名识别平台，域名不明确时必须手动选择。"
        icon="⇩"
      >
        <div class="import-grid">
          <div class="cookie-drop">
            <Dropzone
              accept=".txt,text/plain"
              :max-size="MAX_COOKIE_BYTES"
              label="拖入 cookies.txt，或点击选择文件"
              data-test="parser-dropzone"
              @files="onCookieFiles"
              @reject="onDropReject"
            />
            <p class="text-hint">仅支持 Netscape cookies.txt，最大 32 KiB；文件值不会在页面回显，写入后机器人自动热加载，无需重启。</p>
          </div>
          <div class="import-target">
            <p class="field-label">导入目标平台</p>
            <Listbox
              :model-value="selectedPlatform"
              :options="importOptions"
              label="导入目标平台"
              data-test="parser-platform-select"
              @update:model-value="choosePlatform"
            />
            <p v-if="activePlatform && !activePlatform.hasCookies" class="notice error">
              该平台不支持 Cookie 导入。
            </p>
            <div class="form-actions">
              <AppButton
                variant="primary"
                :disabled="!canImport"
                data-test="parser-import"
                @click="importCookies"
              >
                {{ importing ? '导入中…' : '导入 Cookie' }}
              </AppButton>
              <span v-if="pendingFileName" class="hint">已读取 {{ pendingFileName }}</span>
            </div>
          </div>
        </div>

        <p v-if="detecting" class="notice" role="status">正在识别平台…</p>
        <p v-if="detectError" class="notice error" role="alert" data-test="parser-detect-error">
          {{ detectError }}
        </p>

        <div
          v-if="detection"
          class="detect"
          :class="`detect-${detection.status}`"
          data-test="parser-detect-status"
        >
          <strong v-if="detection.status === 'detected'">平台识别：{{ detection.label }}</strong>
          <strong v-else-if="detection.status === 'ambiguous'">平台识别：多个候选</strong>
          <strong v-else>平台识别：未识别</strong>
          <p>{{ detection.message }}</p>
          <p class="text-hint">
            共 {{ detection.totalRows }} 行 Cookie；命中 {{ detection.matchedRows }} 行<span
              v-if="detection.expiredRows"
              >（{{ detection.expiredRows }} 行已过期）</span
            >。
          </p>
          <ul v-if="detection.matchedDomains.length" class="domain-list" aria-label="命中的 Cookie 域名">
            <li v-for="domain in detection.matchedDomains" :key="domain">{{ domain }}</li>
          </ul>
          <p class="text-hint">导入时只会保留目标平台域名的 Cookie 行，其余域名会被过滤。</p>
          <div v-if="detection.alternatives.length" class="alternatives">
            <span class="text-hint">其他候选：</span>
            <span v-for="item in detection.alternatives" :key="item.platform" class="badge">
              {{ item.label }} · {{ item.matchedRows }} 行
            </span>
          </div>
        </div>

        <p v-if="!choiceConfirmed" class="notice" role="status" data-test="parser-choice-required">
          识别结果不确定，请先在上方显式选择平台。
        </p>
        <p v-if="importError" class="notice error" role="alert" data-test="parser-import-error">
          {{ importError }}
        </p>
        <p v-if="importMessage" class="notice" role="status" data-test="parser-import-status">
          {{ importMessage }}
        </p>
      </SectionCard>

      <SectionCard
        title="Bilibili 扫码登录"
        description="扫码成功后写入登录态；也可在下方粘贴 Cookie / JSON 导入，成功后自动热加载，无需重启。"
        icon="▤"
      >
        <div class="qr-grid">
          <div class="qr-actions">
            <AppButton
              variant="primary"
              :disabled="biliBusy"
              data-test="parser-bili-qr-start"
              @click="startBiliQr"
            >
              {{ biliBusy ? '生成中…' : biliImage ? '刷新二维码' : '生成二维码' }}
            </AppButton>
            <p v-if="biliError" class="notice error" role="alert" data-test="parser-bili-qr-error">
              {{ biliError }}
            </p>
            <p v-if="biliStatus" class="notice" role="status" data-test="parser-bili-qr-status">
              {{ biliStatus }}
            </p>
            <p class="text-hint">二维码只在当前页面显示；请使用 B 站 App 扫码。</p>
          </div>
          <div class="qr-image-wrap">
            <img
              v-if="biliImage"
              :src="biliImage"
              alt="B 站登录二维码"
              class="qr-image"
              data-test="parser-bili-qr-image"
            />
            <p v-else class="empty">尚未生成二维码</p>
          </div>
        </div>

        <div class="paste-import" data-test="parser-bili-paste">
          <h3>粘贴导入 Cookie / JSON</h3>
          <p class="text-hint">
            支持 <code>SESSDATA=…; bili_jct=…; DedeUserID=…</code> 形式的 Cookie、JSON 对象，以及浏览器导出的
            name/value JSON 数组。与扫码共用登录态写入；成功后自动热加载，无需重启机器人。
          </p>
          <AppField
            id="parserBiliPaste"
            label="Cookie 或 JSON"
            hint="只提交、不回显；最大 32 KiB。"
          >
            <textarea
              id="parserBiliPaste"
              v-model="biliPasteText"
              rows="4"
              spellcheck="false"
              autocomplete="off"
              placeholder="SESSDATA=...; bili_jct=...; DedeUserID=..."
              data-test="parser-bili-paste-input"
            />
          </AppField>
          <div class="form-actions">
            <AppButton
              variant="primary"
              :disabled="!canImportBiliPaste"
              data-test="parser-bili-paste-import"
              @click="importBiliPaste"
            >
              {{ biliPasteBusy ? '导入中…' : '粘贴导入' }}
            </AppButton>
            <span class="hint">也可直接粘贴 JSON 对象或数组。</span>
          </div>
          <p
            v-if="biliPasteError"
            class="notice error"
            role="alert"
            data-test="parser-bili-paste-error"
          >
            {{ biliPasteError }}
          </p>
          <p
            v-if="biliPasteStatus"
            class="notice"
            role="status"
            data-test="parser-bili-paste-status"
          >
            {{ biliPasteStatus }}
          </p>
        </div>
      </SectionCard>

      <SectionCard
        title="小红书扫码登录"
        description="二维码由面板内的无头浏览器生成，也可在下方粘贴 Cookie 请求头或 cookies.txt 导入；provider 未装配时扫码会直接报错，不伪造登录。"
        icon="▥"
      >
        <div class="qr-grid">
          <div class="qr-actions">
            <div class="form-actions">
              <AppButton
                variant="primary"
                :disabled="xhsBusy || xhsPhase === 'saving'"
                data-test="parser-xhs-qr-start"
                @click="startXhsQr"
              >
                {{ xhsPhase === 'idle' ? '生成二维码' : '刷新二维码' }}
              </AppButton>
              <AppButton
                v-if="xhsActive"
                data-test="parser-xhs-qr-cancel"
                @click="cancelXhsQr"
              >
                取消扫码
              </AppButton>
              <AppButton
                v-if="xhsPhase === 'ready'"
                variant="primary"
                :disabled="xhsSaving"
                data-test="parser-xhs-save"
                @click="saveXhsQr"
              >
                {{ xhsSaving ? '保存中…' : '保存扫码结果' }}
              </AppButton>
            </div>
            <p class="notice" role="status" data-test="parser-xhs-qr-status">{{ xhsStatusText }}</p>
            <p class="text-hint">二维码约 2 分钟有效；成功后保存解析设置，重启机器人后生效。</p>
          </div>
          <div class="qr-image-wrap">
            <img
              v-if="xhsQrSrc"
              :src="xhsQrSrc"
              alt="小红书登录二维码"
              class="qr-image"
              data-test="parser-xhs-qr-image"
            />
            <p v-else class="empty">尚未生成二维码</p>
          </div>
        </div>

        <div class="paste-import" data-test="parser-xhs-paste">
          <h3>粘贴导入 Cookie 请求头 / cookies.txt</h3>
          <p class="text-hint">
            支持 <code>web_session=…; a1=…</code> 形式的 Cookie 请求头，以及浏览器导出的
            cookies.txt（Netscape 格式）；不支持 JSON。与扫码共用登录态写入；成功后自动热加载，无需重启机器人。
          </p>
          <AppField
            id="parserXhsPaste"
            label="Cookie 请求头或 cookies.txt"
            hint="只提交、不回显；最大 32 KiB。"
          >
            <textarea
              id="parserXhsPaste"
              v-model="xhsPasteText"
              rows="4"
              spellcheck="false"
              autocomplete="off"
              placeholder="web_session=...; a1=..."
              data-test="parser-xhs-paste-input"
            />
          </AppField>
          <div class="form-actions">
            <AppButton
              variant="primary"
              :disabled="!canImportXhsPaste"
              data-test="parser-xhs-paste-import"
              @click="importXhsPaste"
            >
              {{ xhsPasteBusy ? '导入中…' : '粘贴导入' }}
            </AppButton>
            <span class="hint">也可直接粘贴 Netscape cookies.txt 文本。</span>
          </div>
          <p
            v-if="xhsPasteError"
            class="notice error"
            role="alert"
            data-test="parser-xhs-paste-error"
          >
            {{ xhsPasteError }}
          </p>
          <p
            v-if="xhsPasteStatus"
            class="notice"
            role="status"
            data-test="parser-xhs-paste-status"
          >
            {{ xhsPasteStatus }}
          </p>
        </div>
      </SectionCard>

      <SectionCard
        title="代理优先级"
        description="优先级：平台独立代理 → 通用代理 → 直连；无论哪一级，地址格式无效时都会回退到下一级，地址只写不读（只显示掩码）。"
        icon="⇄"
      >
        <template #actions>
          <AppButton size="sm" :disabled="proxyLoading" @click="loadProxy">刷新</AppButton>
        </template>

        <p v-if="proxyLoading" class="notice" role="status">正在加载代理配置…</p>
        <p v-if="proxyError" class="notice error" role="alert" data-test="parser-proxy-error">
          {{ proxyError }}
        </p>

        <template v-if="proxy">
          <ol class="rule-list">
            <li
              v-for="rule in proxy.rules"
              :key="rule.source"
              :data-test="`parser-proxy-rule-${rule.source}`"
            >
              <span class="rule-priority" aria-hidden="true">{{ rule.priority }}</span>
              <div class="rule-body">
                <strong>{{ ruleLabel(rule.source) }}</strong>
                <p class="text-hint">{{ rule.detail }}</p>
              </div>
              <span class="badge" :class="rule.supported ? 'ok' : 'warn'">
                {{ rule.supported ? '可用' : '不可用' }}
              </span>
            </li>
          </ol>

          <div class="proxy-state" data-test="parser-proxy-general">
            <StatusDot
              :tone="
                proxy.general.configured
                  ? proxy.general.valid === false
                    ? 'warn'
                    : 'good'
                  : 'unknown'
              "
              :label="
                proxy.general.configured
                  ? `通用代理已配置（${proxy.general.masked || '已隐藏'}）`
                  : '通用代理未配置'
              "
            />
            <span v-if="proxy.general.valid === false" class="badge warn">地址格式无效</span>
          </div>

          <div class="form-grid">
            <AppField
              id="parserProxyUrl"
              label="通用代理地址"
              hint="只写不读；留空保持现有地址。仅支持 http / https，SOCKS 未安装时会被明确拒绝。"
            >
              <input
                id="parserProxyUrl"
                v-model="proxyUrl"
                type="password"
                autocomplete="new-password"
                placeholder="http://127.0.0.1:7890"
                data-test="parser-proxy-url"
              />
            </AppField>
            <div class="proxy-clear">
              <AppSwitch
                :model-value="clearProxy"
                label="清除现有代理地址"
                data-test="parser-proxy-clear"
                @update:model-value="setClearProxy"
              />
            </div>
          </div>

          <h3>各平台代理</h3>
          <ul class="proxy-platforms">
            <li
              v-for="row in proxyPlatformRows"
              :key="row.key"
              :data-test="`parser-proxy-effective-${row.key}`"
            >
              <div class="proxy-platform-text">
                <strong>{{ row.label }}</strong>
                <span class="text-hint">
                  {{
                    row.effective === 'proxy'
                      ? row.source === 'platform_proxy'
                        ? '当前使用平台独立代理'
                        : '当前使用通用代理'
                      : '当前直连'
                  }}
                  · {{ row.reason }}
                </span>
                <span
                  class="badge"
                  :class="row.proxyConfigured ? (row.proxyValid === false ? 'warn' : 'ok') : ''"
                  :data-test="`parser-proxy-platform-masked-${row.key}`"
                >
                  {{
                    row.proxyConfigured
                      ? row.proxyValid === false
                        ? '平台代理地址无效'
                        : `平台代理 ${row.proxyMasked}`
                      : '平台代理未配置'
                  }}
                </span>
              </div>
              <div class="proxy-platform-controls">
                <AppField
                  :id="`parserProxyPlatform-${row.key}`"
                  label="平台独立代理"
                  hint="只写不读；留空保持不变，清除请用右侧开关。"
                >
                  <input
                    :id="`parserProxyPlatform-${row.key}`"
                    :value="platformProxyUrlDraft[row.key] ?? ''"
                    type="password"
                    autocomplete="new-password"
                    placeholder="http://127.0.0.1:7890"
                    :data-test="`parser-proxy-platform-url-${row.key}`"
                    @input="setProxyPlatformUrl(row.key, $event)"
                  />
                </AppField>
                <div class="proxy-platform-actions">
                  <AppSwitch
                    :model-value="platformProxyClearDraft[row.key] === true"
                    label="清除平台独立代理"
                    :data-test="`parser-proxy-platform-clear-${row.key}`"
                    @update:model-value="(value) => setProxyPlatformClear(row.key, value)"
                  />
                  <AppSwitch
                    :model-value="proxyDraft[row.key] === true"
                    :label="`${row.label} 使用代理`"
                    :data-test="`parser-proxy-toggle-${row.key}`"
                    @update:model-value="(value) => setProxyDraft(row.key, value)"
                  />
                </div>
              </div>
            </li>
          </ul>

          <div class="form-actions">
            <AppButton
              variant="primary"
              :disabled="proxySaving"
              data-test="parser-proxy-save"
              @click="saveProxy"
            >
              {{ proxySaving ? '保存中…' : '保存代理设置' }}
            </AppButton>
            <span class="hint">保存后需重启机器人生效。</span>
          </div>
          <p v-if="proxyMessage" class="notice" role="status" data-test="parser-proxy-status">
            {{ proxyMessage }}
          </p>
        </template>
      </SectionCard>

      <SectionCard
        title="OAuth 登录"
        description="本仓库没有配置 OAuth provider；不提供假流程，只保留禁用入口。"
        icon="◇"
      >
        <p v-if="oauthError" class="notice error" role="alert" data-test="parser-oauth-error">
          {{ oauthError }}
        </p>
        <div v-else-if="oauth" class="oauth-status" data-test="parser-oauth-status">
          <StatusDot
            :tone="oauth.supported ? 'good' : 'unknown'"
            :label="oauth.supported ? 'OAuth 已启用' : 'OAuth 未配置'"
          />
          <p class="notice">{{ oauth.reason }}</p>
          <p class="text-hint">
            当前可用：{{ oauth.methods.map(methodLabel).join('、') }}。OAuth 入口保持禁用，未伪造任何授权流程。
          </p>
          <AppButton disabled data-test="parser-oauth-disabled">
            {{ oauth.supported ? 'OAuth 登录' : 'OAuth 登录（provider 未配置）' }}
          </AppButton>
        </div>
        <p v-else class="text-hint">正在读取 OAuth 状态…</p>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped>
.parsers-page {
  display: grid;
  gap: var(--gap-grid);
}

.head-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.platform-panel {
  display: grid;
  gap: 6px;
}

.status-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.tab-dot {
  margin-left: 5px;
  color: var(--accent);
  font-size: 10px;
  vertical-align: super;
}

.badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border: 1px solid var(--line-soft);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-7);
  font-size: var(--fs-12);
}

.badge.ok {
  border-color: var(--line-soft);
  color: var(--accent);
}

.badge.warn {
  color: var(--warn, var(--danger));
}

.import-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: var(--gap-grid);
  align-items: start;
}

.cookie-drop :deep(.dropzone small) {
  display: none;
}

.import-target {
  display: grid;
  gap: 8px;
  align-content: start;
}

.field-label {
  margin: 0;
  color: var(--text-5);
  font-size: var(--fs-13);
}

.detect {
  display: grid;
  gap: 6px;
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.detect-ambiguous,
.detect-unknown {
  border-color: var(--danger-border);
}

.detect p {
  margin: 0;
}

.domain-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.domain-list li {
  padding: 2px 8px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-8);
  color: var(--text-6);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--fs-12);
}

.alternatives {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.qr-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 180px;
  gap: var(--gap-grid);
  align-items: start;
}

.paste-import {
  display: grid;
  gap: 10px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--line-faint);
}

.paste-import h3 {
  margin: 0;
}

.paste-import p {
  margin: 0;
}

.paste-import code {
  padding: 1px 5px;
  border-radius: var(--r-8);
  background: var(--surface-2);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.qr-actions {
  display: grid;
  gap: 10px;
  align-content: start;
}

.qr-actions p {
  margin: 0;
}

.qr-image-wrap {
  display: grid;
  place-items: center;
  min-height: 180px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.qr-image {
  width: 168px;
  height: 168px;
  object-fit: contain;
  border-radius: var(--r-8);
  background: #fff;
}

.rule-list {
  display: grid;
  gap: 8px;
  margin: 0 0 14px;
  padding: 0;
  list-style: none;
}

.rule-list li {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: start;
  padding: 10px 12px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-9);
  background: var(--surface-2);
}

.rule-priority {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: var(--fs-12);
  font-weight: 600;
}

.rule-body p {
  margin: 2px 0 0;
}

.proxy-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.proxy-clear {
  display: flex;
  align-items: end;
}

.proxy-platforms {
  display: grid;
  gap: 6px;
  margin: 10px 0 16px;
  padding: 0;
  list-style: none;
}

.proxy-platforms li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 12px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-9);
}

.proxy-platform-text {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.proxy-platform-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 12px;
}

.proxy-platform-controls .field {
  min-width: 240px;
}

.proxy-platform-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.oauth-status {
  display: grid;
  justify-items: start;
  gap: 10px;
}

.oauth-status p {
  margin: 0;
}

@media (max-width: 800px) {
  .import-grid,
  .qr-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .rule-list li {
    grid-template-columns: 28px minmax(0, 1fr);
  }
}
</style>
