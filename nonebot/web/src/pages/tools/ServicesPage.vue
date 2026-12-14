<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import StatusDot from '../../components/ui/StatusDot.vue'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'

type RenderStatus = {
  ok: boolean | null
  ready: boolean | null
  deployment: string
  renders: number
  failures: number
  error: string
}

type RendererState = {
  url: string
  source: string
  editable: boolean
  status: RenderStatus | null
}

type RendererResponse = {
  url?: unknown
  source?: unknown
  editable?: unknown
  status?: unknown
}

type EmbeddingState = {
  configured: boolean
  provider: string
  model: string
}

type EmbeddingResponse = {
  configured?: unknown
  provider?: unknown
  model?: unknown
}

type RebuildSource = {
  name: string
  bytes: number
  kind: string
  chunks: number
}

type RebuildRun = {
  state: string
  phase: string
  message: string
  done: number
  total: number
  started_at: number
  finished_at: number
}

type RebuildResponse = {
  configured?: unknown
  provider?: unknown
  model?: unknown
  active_index?: unknown
  service?: unknown
  sources?: unknown
  knowledge_count?: unknown
  profile_count?: unknown
  rebuild?: unknown
}

type RebuildState = {
  configured: boolean
  provider: string
  model: string
  active_index: string
  service: string
  sources: RebuildSource[]
  knowledge_count: number
  profile_count: number
  rebuild: RebuildRun
}

const POLL_INTERVAL = 5000

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const renderer = ref<RendererState>({
  url: '',
  source: 'shared',
  editable: true,
  status: null,
})
const rendererUrl = ref('')
const rendererLoading = ref(true)
const rendererChecking = ref(false)
const rendererSaving = ref(false)
const rendererError = ref('')
const rendererStatusError = ref('')
const rendererSaveError = ref('')

const embedding = ref<EmbeddingState>({
  configured: false,
  provider: 'SiliconFlow',
  model: 'BAAI/bge-m3',
})
const embeddingKey = ref('')
const embeddingLoading = ref(true)
const embeddingSaving = ref(false)
const embeddingError = ref('')
const embeddingSaveError = ref('')
const embeddingSaveNotice = ref('')

const rebuildInfo = ref<RebuildState>({
  configured: false,
  provider: 'SiliconFlow',
  model: 'BAAI/bge-m3',
  active_index: '',
  service: 'qqbot-rag-cloud',
  sources: [],
  knowledge_count: 0,
  profile_count: 0,
  rebuild: emptyRun(),
})
const rebuildLoading = ref(true)
const rebuildStarting = ref(false)
const rebuildError = ref('')
const rebuildActionError = ref('')

let pollTimer: number | undefined
let pollBusy = false
let disposed = false

const rendererReadonly = computed(() => !renderer.value.editable)
const rendererSourceLabel = computed(() =>
  renderer.value.source === 'environment' ? '由进程环境管理' : '共享配置',
)
const rendererReadyLabel = computed(() =>
  renderer.value.status?.ready === true ? '就绪' : '未就绪',
)
const rendererReadyTone = computed<'good' | 'warn' | 'bad'>(() => {
  const status = renderer.value.status
  if (status?.ready === true) return 'good'
  if (status?.ok === false || status?.error) return 'bad'
  return 'warn'
})
const rendererDeploymentLabel = computed(() => {
  const status = renderer.value.status
  if (!status) return '未知'
  if (status.deployment === 'container') return 'Docker 容器'
  if (status.deployment === 'process') return '本机进程'
  if (status.deployment) return status.deployment
  return status.ok === false ? '连接不可用' : '未报告'
})
const rendererRenders = computed(() => renderer.value.status?.renders ?? 0)
const rendererFailures = computed(() => renderer.value.status?.failures ?? 0)
const rendererStatusDetail = computed(() => renderer.value.status?.error ?? '')

const keyConfigured = computed(() => embedding.value.configured)
const keyConfiguredTone = computed<'good' | 'warn'>(() =>
  keyConfigured.value ? 'good' : 'warn',
)
const embeddingProvider = computed(() => embedding.value.provider || rebuildInfo.value.provider)
const embeddingModel = computed(() => embedding.value.model || rebuildInfo.value.model)
const keyConfiguredLabel = computed(() =>
  keyConfigured.value
    ? `已配置 · ${embeddingProvider.value} · ${embeddingModel.value}`
    : '未配置',
)

const rebuildRun = computed(() => rebuildInfo.value.rebuild)
const rebuildSources = computed(() => rebuildInfo.value.sources)
const rebuildState = computed(() => rebuildRun.value.state || 'idle')
const rebuildActive = computed(() => ['starting', 'running'].includes(rebuildState.value))
const rebuildStatusLabel = computed(() => {
  const labels: Record<string, string> = {
    idle: '尚未重建',
    starting: '正在启动',
    running: '重建中',
    success: '已完成',
    failed: '失败',
  }
  return labels[rebuildState.value] ?? rebuildState.value
})
const rebuildDetail = computed(() => {
  const run = rebuildRun.value
  if (run.state === 'running') {
    const progress = run.total > 0 ? ` ${run.done}/${run.total}` : ''
    return `${run.message || '正在重建 RAG 索引'}${progress}`
  }
  if (run.state === 'starting') return run.message || '正在启动重建任务'
  if (run.state === 'success') {
    return run.message || (run.total > 0 ? `重建完成，共 ${run.total} 块` : '重建完成')
  }
  if (run.state === 'failed') return run.message || '上次重建失败'
  return run.message || '尚未重建'
})
const rebuildPercent = computed(() => {
  const run = rebuildRun.value
  if (run.total <= 0) return 0
  return Math.min(100, Math.round((run.done / run.total) * 100))
})
const rebuildCanStart = computed(
  () =>
    keyConfigured.value &&
    rebuildSources.value.length > 0 &&
    !rebuildActive.value &&
    !rebuildStarting.value,
)
const rebuildButtonLabel = computed(() => {
  if (rebuildStarting.value) return '正在提交…'
  if (rebuildActive.value) return '重建中…'
  return '重建 RAG 索引'
})
const rebuildHint = computed(() => {
  if (!keyConfigured.value) return '请先保存有效的硅基流动 API Key。'
  if (!rebuildSources.value.length) return 'knowledge/ 下没有可索引的 .md 或 .txt 文件。'
  if (rebuildActive.value) return '重建期间检索继续使用旧索引，可随时刷新查看进度。'
  return '将调用硅基流动 API，可能耗时并产生费用；完成前旧索引继续服务。'
})

function emptyRun(): RebuildRun {
  return {
    state: 'idle',
    phase: '',
    message: '',
    done: 0,
    total: 0,
    started_at: 0,
    finished_at: 0,
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function count(value: unknown): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function errorText(exc: unknown, fallback: string): string {
  if (exc instanceof ApiError) return exc.message || fallback
  if (exc instanceof Error && exc.message) return exc.message
  return fallback
}

function formatBytes(value: number): string {
  if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${value} B`
}

function sourceMeta(source: RebuildSource): string {
  if (source.kind === 'profile') return `${source.chunks} 块`
  return formatBytes(source.bytes)
}

function normalizeStatus(value: unknown): RenderStatus | null {
  const record = asRecord(value)
  if (!Object.keys(record).length) return null
  return {
    ok: typeof record.ok === 'boolean' ? record.ok : null,
    ready: typeof record.ready === 'boolean' ? record.ready : null,
    deployment: text(record.deployment),
    renders: count(record.renders),
    failures: count(record.failures),
    error: text(record.error),
  }
}

function applyRenderer(data: RendererResponse): void {
  const url = text(data.url)
  renderer.value = {
    url,
    source: text(data.source) || 'shared',
    editable: data.editable !== false,
    status: normalizeStatus(data.status),
  }
  rendererUrl.value = url
}

function applyEmbedding(data: EmbeddingResponse): void {
  embedding.value = {
    configured: data.configured === true,
    provider: text(data.provider) || 'SiliconFlow',
    model: text(data.model) || 'BAAI/bge-m3',
  }
}

function normalizeSources(value: unknown): RebuildSource[] {
  if (!Array.isArray(value)) return []
  const sources: RebuildSource[] = []
  for (const item of value) {
    const record = asRecord(item)
    const name = text(record.name)
    if (!name) continue
    sources.push({
      name,
      bytes: count(record.bytes),
      kind: text(record.kind) || 'knowledge',
      chunks: count(record.chunks),
    })
  }
  return sources
}

function normalizeRun(value: unknown): RebuildRun {
  const record = asRecord(value)
  return {
    state: text(record.state).toLowerCase() || 'idle',
    phase: text(record.phase),
    message: text(record.message),
    done: count(record.done),
    total: count(record.total),
    started_at: count(record.started_at),
    finished_at: count(record.finished_at),
  }
}

function applyRebuild(data: RebuildResponse): void {
  rebuildInfo.value = {
    configured: data.configured === true,
    provider: text(data.provider) || embedding.value.provider,
    model: text(data.model) || embedding.value.model,
    active_index: text(data.active_index),
    service: text(data.service) || 'qqbot-rag-cloud',
    sources: normalizeSources(data.sources),
    knowledge_count: count(data.knowledge_count),
    profile_count: count(data.profile_count),
    rebuild: normalizeRun(data.rebuild),
  }
  if (data.configured === true) embedding.value.configured = true
}

async function loadRenderer(): Promise<void> {
  rendererLoading.value = true
  rendererError.value = ''
  try {
    applyRenderer(await api.get<RendererResponse>('/api/renderer'))
  } catch (exc) {
    rendererError.value = errorText(exc, '读取渲染服务失败')
  } finally {
    rendererLoading.value = false
  }
}

async function refreshRenderer(): Promise<void> {
  rendererChecking.value = true
  rendererStatusError.value = ''
  try {
    applyRenderer(await api.get<RendererResponse>('/api/renderer'))
  } catch (exc) {
    rendererStatusError.value = errorText(exc, '检查渲染服务状态失败')
  } finally {
    rendererChecking.value = false
  }
}

async function saveRenderer(): Promise<void> {
  if (rendererReadonly.value || rendererSaving.value) return
  rendererSaveError.value = ''
  const url = rendererUrl.value.trim()
  if (!url) {
    rendererSaveError.value = '请填写渲染地址'
    return
  }
  rendererSaving.value = true
  try {
    applyRenderer(await api.post<RendererResponse>('/api/renderer', { url }))
    toast.push('渲染地址已保存', 'success')
    await refreshRenderer()
  } catch (exc) {
    rendererSaveError.value = errorText(exc, '保存渲染地址失败')
  } finally {
    rendererSaving.value = false
  }
}

async function loadEmbedding(): Promise<void> {
  embeddingLoading.value = true
  embeddingError.value = ''
  try {
    applyEmbedding(await api.get<EmbeddingResponse>('/api/embedding'))
  } catch (exc) {
    embeddingError.value = errorText(exc, '读取 Embedding 配置失败')
  } finally {
    embeddingLoading.value = false
  }
}

function refreshEmbedding(): void {
  void loadEmbedding()
  void loadRebuild()
}

function validKey(value: string): boolean {
  return value.startsWith('sk-') && value.length >= 8 && value.length <= 512 && !/\s/.test(value)
}

async function saveEmbeddingKey(): Promise<void> {
  embeddingSaveError.value = ''
  embeddingSaveNotice.value = ''
  const key = embeddingKey.value.trim()
  if (!key) {
    embeddingSaveError.value = '请填写 API Key'
    return
  }
  if (!validKey(key)) {
    embeddingSaveError.value = 'API Key 格式无效：须以 sk- 开头、8–512 位且不含空白。'
    return
  }
  embeddingSaving.value = true
  try {
    const data = await api.post<{ configured?: unknown }>('/api/embedding', { api_key: key })
    embeddingKey.value = ''
    embedding.value.configured = data.configured !== false
    embeddingSaveNotice.value = 'API Key 已保存；之后不会回显。'
    toast.push('API Key 已保存', 'success')
    await loadRebuild(true)
  } catch (exc) {
    embeddingSaveError.value = errorText(exc, '保存 API Key 失败')
  } finally {
    embeddingSaving.value = false
  }
}

async function loadRebuild(silent = false): Promise<void> {
  if (!silent) rebuildLoading.value = true
  rebuildError.value = ''
  try {
    applyRebuild(await api.get<RebuildResponse>('/api/embedding/rebuild'))
  } catch (exc) {
    rebuildError.value = errorText(exc, '读取重建状态失败')
  } finally {
    if (!silent) rebuildLoading.value = false
  }
}

async function startRebuild(): Promise<void> {
  if (!rebuildCanStart.value) return
  const current = rebuildInfo.value
  const names = current.sources.map((source) => source.name)
  const listed =
    names.length <= 3
      ? names.join('；')
      : `${names.slice(0, 3).join('；')} 等 ${names.length} 个来源`
  const confirmed = await ask({
    title: '确认重建 RAG 索引',
    message: `将重新分块并向量化 ${listed}。这会调用硅基流动 API，可能耗时并产生费用；完成前旧索引继续服务。`,
    confirmText: '开始重建',
  })
  if (!confirmed || disposed) return
  rebuildStarting.value = true
  rebuildActionError.value = ''
  try {
    const data = await api.post<{ rebuild?: unknown }>('/api/embedding/rebuild', { confirm: true })
    if (data && typeof data === 'object' && 'rebuild' in data) {
      rebuildInfo.value.rebuild = normalizeRun(data.rebuild)
    }
    toast.push('RAG 索引重建任务已启动', 'success')
    await loadRebuild(true)
  } catch (exc) {
    rebuildActionError.value = errorText(exc, '启动重建失败')
    toast.push(rebuildActionError.value, 'error')
    await loadRebuild(true)
  } finally {
    rebuildStarting.value = false
  }
}

function startPolling(): void {
  if (pollTimer !== undefined || disposed) return
  pollTimer = window.setInterval(() => {
    if (disposed || document.hidden || pollBusy) return
    pollBusy = true
    void loadRebuild(true).finally(() => {
      pollBusy = false
    })
  }, POLL_INTERVAL)
}

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function syncPolling(): void {
  if (rebuildActive.value) startPolling()
  else stopPolling()
}

function onVisibilityChange(): void {
  if (document.hidden) {
    stopPolling()
    return
  }
  if (rebuildActive.value) {
    void loadRebuild(true)
    startPolling()
  }
}

watch(rebuildActive, syncPolling)

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void loadRenderer()
  void loadEmbedding()
  void loadRebuild()
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <div class="services-page" data-test="services-page">
    <SectionCard
      title="图片渲染服务"
      description="所有卡片共用本机渲染服务，地址保存后立即生效。"
      icon="▤"
      data-test="renderer-section"
    >
      <template #actions>
        <span v-if="!rendererLoading && !rendererError" class="pill" data-test="renderer-source">
          {{ rendererSourceLabel }}
        </span>
      </template>

      <div v-if="rendererLoading" class="notice" data-test="renderer-loading">
        正在读取渲染服务…
      </div>
      <div v-else-if="rendererError" class="notice error" role="alert" data-test="renderer-error">
        <span>{{ rendererError }}</span>
        <AppButton size="sm" data-test="renderer-retry" @click="loadRenderer">重试</AppButton>
      </div>
      <template v-else>
        <div
          v-if="rendererReadonly"
          class="notice readonly-notice"
          role="status"
          data-test="renderer-readonly"
        >
          渲染地址由进程环境 <code>QQBOT_RENDER_URL</code> 管理，本页只读；如需修改请在启动环境中调整。
        </div>

        <AppField
          id="renderer-url"
          label="统一渲染地址"
          hint="仅接受本机回环 HTTP 地址，例如 http://127.0.0.1:3100。"
        >
          <input
            id="renderer-url"
            v-model="rendererUrl"
            type="url"
            inputmode="url"
            placeholder="http://127.0.0.1:3100"
            autocomplete="off"
            data-test="renderer-url"
            :disabled="rendererReadonly || rendererSaving"
          />
        </AppField>

        <div class="form-actions">
          <AppButton
            variant="primary"
            data-test="renderer-save"
            :disabled="rendererReadonly || rendererSaving || !rendererUrl.trim()"
            @click="saveRenderer"
          >
            {{ rendererSaving ? '保存中…' : '保存地址' }}
          </AppButton>
          <AppButton
            data-test="renderer-check"
            :disabled="rendererChecking || rendererSaving"
            @click="refreshRenderer"
          >
            {{ rendererChecking ? '检查中…' : '检查状态' }}
          </AppButton>
          <span class="hint">保存后立即生效，无需重启。</span>
        </div>

        <p
          v-if="rendererSaveError"
          class="notice error services-inline"
          role="alert"
          data-test="renderer-save-error"
        >
          {{ rendererSaveError }}
        </p>

        <div class="zone-grid" data-test="renderer-status">
          <div class="metric" data-test="renderer-ready">
            <span>状态</span>
            <strong>
              <StatusDot :tone="rendererReadyTone" :label="rendererReadyLabel" />
            </strong>
          </div>
          <div class="metric" data-test="renderer-deployment">
            <span>部署</span>
            <strong>{{ rendererDeploymentLabel }}</strong>
          </div>
          <div class="metric" data-test="renderer-renders">
            <span>成功渲染</span>
            <strong>{{ rendererRenders }}</strong>
          </div>
          <div class="metric" data-test="renderer-failures">
            <span>失败</span>
            <strong>{{ rendererFailures }}</strong>
          </div>
        </div>

        <p
          v-if="rendererStatusDetail"
          class="notice error services-inline"
          role="alert"
          data-test="renderer-status-error"
        >
          {{ rendererStatusDetail }}
        </p>
        <p
          v-if="rendererStatusError"
          class="notice error services-inline"
          role="alert"
          data-test="renderer-check-error"
        >
          {{ rendererStatusError }}
        </p>
      </template>
    </SectionCard>

    <SectionCard
      title="知识库 Embedding"
      description="硅基流动 · BAAI/bge-m3 · 只在这里配置 API Key。"
      icon="◈"
      data-test="embedding-section"
    >
      <div v-if="embeddingLoading" class="notice" data-test="embedding-loading">
        正在读取 Embedding 配置…
      </div>
      <div v-else-if="embeddingError" class="notice error" role="alert" data-test="embedding-error">
        <span>{{ embeddingError }}</span>
        <AppButton size="sm" data-test="embedding-retry" @click="loadEmbedding">重试</AppButton>
      </div>
      <template v-else>
        <div class="embedding-state" role="status" data-test="embedding-state">
          <StatusDot :tone="keyConfiguredTone" :label="keyConfiguredLabel" />
          <span class="pill">{{ keyConfigured ? 'API Key 已配置' : 'API Key 未配置' }}</span>
        </div>

        <AppField
          id="embedding-key"
          label="硅基流动 API Key"
          hint="只填以 sk- 开头的 API Key；保存后不再回显，模型与接口固定。"
        >
          <input
            id="embedding-key"
            v-model="embeddingKey"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            :placeholder="keyConfigured ? '已配置，重新输入可覆盖' : 'sk-...'"
            data-test="embedding-key"
            :disabled="embeddingSaving"
          />
        </AppField>

        <div class="form-actions">
          <AppButton
            variant="primary"
            data-test="embedding-save"
            :disabled="embeddingSaving || !embeddingKey.trim()"
            @click="saveEmbeddingKey"
          >
            {{ embeddingSaving ? '保存中…' : '保存密钥' }}
          </AppButton>
          <AppButton
            data-test="embedding-refresh"
            :disabled="embeddingLoading || embeddingSaving"
            @click="refreshEmbedding"
          >
            刷新状态
          </AppButton>
        </div>

        <p
          v-if="embeddingSaveError"
          class="notice error services-inline"
          role="alert"
          data-test="embedding-save-error"
        >
          {{ embeddingSaveError }}
        </p>
        <p
          v-if="embeddingSaveNotice"
          class="notice services-inline"
          role="status"
          data-test="embedding-save-notice"
        >
          {{ embeddingSaveNotice }}
        </p>

        <p class="hint services-note">
          这里只配置硅基流动 API Key（以 <code>sk-</code> 开头）；模型固定为
          <code>BAAI/bge-m3</code>，接口固定为
          <code>https://api.siliconflow.cn/v1/embeddings</code>。密钥保存到
          <code>nonebot/data/embedding_secrets.json</code>（权限 600，不回显），保存后下一次
          向量请求生效。
        </p>
      </template>
    </SectionCard>

    <SectionCard
      title="RAG 索引重建"
      description="从 knowledge/ 与角色语料重新分块并生成 SiliconFlow 向量，完成前旧索引继续服务。"
      icon="⟳"
      data-test="embedding-rebuild-section"
    >
      <template #actions>
        <span
          v-if="!rebuildLoading && !rebuildError"
          class="pill"
          data-test="embedding-rebuild-pill"
        >
          {{ rebuildStatusLabel }}
        </span>
      </template>

      <div v-if="rebuildLoading" class="notice" data-test="embedding-rebuild-loading">
        正在读取重建状态…
      </div>
      <div
        v-else-if="rebuildError"
        class="notice error"
        role="alert"
        data-test="embedding-rebuild-load-error"
      >
        <span>{{ rebuildError }}</span>
        <AppButton size="sm" data-test="embedding-rebuild-retry" @click="loadRebuild()">
          重试
        </AppButton>
      </div>
      <template v-else>
        <div class="rebuild-status" role="status" data-test="embedding-rebuild-state">
          <span class="pill">{{ rebuildStatusLabel }}</span>
          <span class="rebuild-detail" data-test="embedding-rebuild-detail">
            {{ rebuildDetail }}
          </span>
        </div>

        <div
          v-if="rebuildState === 'running' && rebuildRun.total > 0"
          class="bar rebuild-bar"
          aria-hidden="true"
          data-test="embedding-rebuild-progress"
        >
          <i :style="{ width: `${rebuildPercent}%` }" />
        </div>

        <p class="hint services-note">
          <b>重建语料：</b>
          <span v-if="rebuildSources.length">{{ rebuildSources.length }} 个来源</span>
          <span v-else>未找到 knowledge/ 下的 .md 或 .txt 文件</span>
        </p>
        <ul
          v-if="rebuildSources.length"
          class="list-reset source-list"
          data-test="embedding-sources"
        >
          <li
            v-for="source in rebuildSources"
            :key="source.name"
            class="source-item"
            data-test="embedding-source"
          >
            <span class="source-name">{{ source.name }}</span>
            <span class="source-meta">{{ sourceMeta(source) }}</span>
          </li>
        </ul>
        <p class="hint services-note">
          <b>当前索引：</b>
          <code class="index-path" data-test="embedding-active-index">
            {{ rebuildInfo.active_index || '未检测到活动索引（重建时将创建默认索引）' }}
          </code>
          · 服务：<code>{{ rebuildInfo.service }}</code>
        </p>

        <p
          v-if="rebuildActionError"
          class="notice error services-inline"
          role="alert"
          data-test="embedding-rebuild-error"
        >
          {{ rebuildActionError }}
        </p>

        <div class="form-actions">
          <AppButton
            variant="primary"
            data-test="embedding-rebuild-button"
            :disabled="!rebuildCanStart"
            @click="startRebuild"
          >
            {{ rebuildButtonLabel }}
          </AppButton>
          <span class="hint">{{ rebuildHint }}</span>
        </div>
      </template>
    </SectionCard>
  </div>
</template>

<style scoped>
.services-page {
  display: grid;
  gap: var(--gap-card);
}

.services-page > .card + .card {
  margin-top: 0;
}

.services-inline {
  margin-top: 12px;
  overflow-wrap: anywhere;
}

.readonly-notice {
  margin-bottom: 12px;
  overflow-wrap: anywhere;
}

.readonly-notice code {
  overflow-wrap: anywhere;
}

.embedding-state {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  color: var(--text-5);
  font-size: var(--fs-13);
}

.services-note {
  margin: 12px 0 0;
  color: var(--text-7);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.services-note code,
.index-path {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.rebuild-status {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
  font-size: var(--fs-13);
}

.rebuild-detail {
  color: var(--text-5);
  min-width: 0;
  overflow-wrap: anywhere;
}

.rebuild-bar {
  margin: 8px 0 4px;
}

.source-list {
  display: grid;
  gap: 6px;
  margin-top: 8px;
}

.source-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
}

.source-name {
  min-width: 0;
  overflow-wrap: anywhere;
}

.source-meta {
  flex: 0 0 auto;
  color: var(--text-8);
  font-size: var(--fs-12);
  white-space: nowrap;
}

@media (max-width: 640px) {
  .source-item {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }
}
</style>
