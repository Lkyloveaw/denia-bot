<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../api/useApi'
import AppButton from '../components/ui/AppButton.vue'
import SectionCard from '../components/ui/SectionCard.vue'

type SubscriptionItem = {
  id: string
  kind: string
  scope: string
  enabled: boolean
  next_due: string | null
  last_delivery: string | null
  failure: string | null
  title: string | null
  source_url: string | null
}

type SourceError = { kind: string; reason: string }

type SummarySource = {
  id: string
  kind: string
  title: string | null
  source_url: string | null
}

type Summary = {
  generated_at: string
  model: string | null
  bullets: string[]
  paragraph: string
  fallback: boolean
  error: string | null
  sources: SummarySource[]
  new_ids: string[]
  baseline: boolean
  cached: boolean
  warning: string | null
  items_truncated: boolean
}

const KIND_META = [
  {
    kind: 'weather',
    label: '天气推送',
    icon: '☀',
    description: '每日天气推送目标与最近发送日期。',
  },
  {
    kind: 'bilibili',
    label: 'B 站动态',
    icon: '◈',
    description: 'B 站 UP 主订阅、错误码与最近成功投递。',
  },
  {
    kind: 'game_event',
    label: '游戏活动',
    icon: '◆',
    description: '游戏官方活动提醒的会话、游戏范围与投递状态。',
  },
  {
    kind: 'epic_free',
    label: 'Epic 免费游戏',
    icon: '◇',
    description: 'Epic 免费游戏推送目标与上次发送时间。',
  },
  {
    kind: 'disaster',
    label: '灾害预警',
    icon: '⚠',
    description: '灾害预警推送开关与目标。',
  },
] as const

const api = useApi()
const items = ref<SubscriptionItem[]>([])
const sourceErrors = ref<SourceError[]>([])
const snapshotLoading = ref(true)
const snapshotBusy = ref(false)
const loadError = ref('')

const summary = ref<Summary | null>(null)
const summaryLoading = ref(true)
const summaryBusy = ref(false)
const summaryError = ref('')
const refreshError = ref('')

const groups = computed(() =>
  KIND_META.map((meta) => ({
    ...meta,
    items: items.value.filter((item) => item.kind === meta.kind),
    error: sourceErrors.value.find((error) => error.kind === meta.kind) ?? null,
  })).filter((group) => group.items.length > 0 || group.error !== null),
)

const enabledCount = computed(() => items.value.filter((item) => item.enabled).length)
const hasItems = computed(() => items.value.length > 0)
const showEmpty = computed(
  () => !snapshotLoading.value && !loadError.value && !hasItems.value,
)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function safeUrl(value: unknown): string | null {
  const url = text(value)
  return /^https?:\/\/[^\s]+$/i.test(url) ? url : null
}

function parseItem(value: unknown): SubscriptionItem | null {
  if (!isRecord(value)) return null
  const id = text(value.id)
  const kind = text(value.kind)
  if (!id || !kind) return null
  return {
    id,
    kind,
    scope: text(value.scope),
    enabled: value.enabled === true,
    next_due: text(value.next_due) || null,
    last_delivery: text(value.last_delivery) || null,
    failure: text(value.failure) || null,
    title: text(value.title) || null,
    source_url: safeUrl(value.source_url),
  }
}

function parseSourceError(value: unknown): SourceError | null {
  if (!isRecord(value)) return null
  const kind = text(value.kind)
  const reason = text(value.reason)
  if (!kind || !reason) return null
  return { kind, reason }
}

function parseSummarySource(value: unknown): SummarySource | null {
  if (!isRecord(value)) return null
  const id = text(value.id)
  const kind = text(value.kind)
  if (!id || !kind) return null
  return {
    id,
    kind,
    title: text(value.title) || null,
    source_url: safeUrl(value.source_url),
  }
}

function parseSummary(value: unknown): Summary {
  if (!isRecord(value)) throw new Error('摘要数据格式无效')
  const bullets = Array.isArray(value.bullets)
    ? value.bullets.map(text).filter((bullet) => bullet !== '')
    : []
  const sources = Array.isArray(value.sources)
    ? value.sources
        .map(parseSummarySource)
        .filter((source): source is SummarySource => source !== null)
    : []
  const newIds = Array.isArray(value.new_ids)
    ? value.new_ids.filter((id): id is string => typeof id === 'string')
    : []
  return {
    generated_at: text(value.generated_at),
    model: text(value.model) || null,
    bullets,
    paragraph: text(value.paragraph),
    fallback: value.fallback === true,
    error: text(value.error) || null,
    sources,
    new_ids: newIds,
    baseline: value.baseline === true,
    cached: value.cached === true,
    warning: text(value.warning) || null,
    items_truncated: value.items_truncated === true,
  }
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function formatTime(value: string | null): string {
  if (!value) return '未知'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function scopeText(scope: string): string {
  const parts = scope.split(':')
  if (parts.length < 2) return scope || '未知'
  const kind = parts[parts.length - 2]
  const target = parts[parts.length - 1]
  const label = kind === 'group' ? '群' : kind === 'private' ? '私聊' : kind
  return `${label} ${target}`
}

function kindLabel(kind: string): string {
  return KIND_META.find((meta) => meta.kind === kind)?.label ?? kind
}

async function loadSnapshot(): Promise<void> {
  snapshotBusy.value = true
  loadError.value = ''
  try {
    const data = await api.get<Record<string, unknown>>('/api/subscriptions')
    items.value = Array.isArray(data.items)
      ? data.items
          .map(parseItem)
          .filter((item): item is SubscriptionItem => item !== null)
      : []
    sourceErrors.value = Array.isArray(data.errors)
      ? data.errors
          .map(parseSourceError)
          .filter((error): error is SourceError => error !== null)
      : []
  } catch (exc) {
    loadError.value = errorText(exc, '订阅数据加载失败')
  } finally {
    snapshotLoading.value = false
    snapshotBusy.value = false
  }
}

async function loadSummary(): Promise<void> {
  summaryLoading.value = true
  summaryError.value = ''
  refreshError.value = ''
  try {
    const data = await api.get<unknown>('/api/subscriptions/summary')
    summary.value = parseSummary(data)
  } catch (exc) {
    summaryError.value = errorText(exc, '订阅摘要加载失败')
  } finally {
    summaryLoading.value = false
  }
}

async function refreshSummary(): Promise<void> {
  summaryBusy.value = true
  refreshError.value = ''
  try {
    const data = await api.post<unknown>('/api/subscriptions/summary', { refresh: true })
    summary.value = parseSummary(data)
    summaryError.value = ''
  } catch (exc) {
    refreshError.value = errorText(exc, '摘要刷新失败')
  } finally {
    summaryBusy.value = false
  }
}

onMounted(() => {
  void Promise.all([loadSnapshot(), loadSummary()])
})
</script>

<template>
  <section class="subscriptions-page" data-test="subscriptions-page">
    <p class="game-manage-link">
      游戏活动订阅可在
      <router-link :to="{ name: 'subscriptions.game' }" data-test="subscriptions-game-link">
        游戏活动管理页
      </router-link>
      中编辑；本页仅展示只读总览。
    </p>

    <div v-if="loadError" class="notice error" role="alert" data-test="subscriptions-load-error">
      <span>订阅数据加载失败：{{ loadError }}</span>
      <AppButton size="sm" :disabled="snapshotBusy" @click="loadSnapshot">重试</AppButton>
    </div>

    <div v-if="sourceErrors.length" class="notice error" role="alert" data-test="subscriptions-degraded">
      <strong>部分来源暂不可用，其他订阅仍可查看：</strong>
      <ul class="degraded-list">
        <li v-for="error in sourceErrors" :key="error.kind">
          {{ kindLabel(error.kind) }}：{{ error.reason }}
        </li>
      </ul>
    </div>

    <SectionCard
      title="订阅总览"
      :description="`${items.length} 个条目，${enabledCount} 个已启用；按来源分组，数据只读。`"
      icon="◎"
    >
      <template #actions>
        <div class="overview-actions">
          <router-link
            class="btn sm"
            :to="{ name: 'subscriptions.manage' }"
            data-test="subscriptions-manage-link"
          >
            管理订阅
          </router-link>
          <AppButton
            size="sm"
            :disabled="snapshotBusy"
            aria-label="刷新订阅数据"
            data-test="subscriptions-refresh"
            @click="loadSnapshot"
          >
            {{ snapshotBusy ? '刷新中…' : '刷新' }}
          </AppButton>
        </div>
      </template>

      <p v-if="snapshotLoading" class="notice" data-test="subscriptions-loading">
        正在读取订阅数据…
      </p>
      <p v-else-if="showEmpty" class="notice" data-test="subscriptions-empty">
        还没有订阅条目。天气、B 站、游戏活动、Epic 和灾害预警的配置会显示在这里。
      </p>
      <p v-else-if="!groups.length" class="notice">
        订阅条目暂不可用，请检查上方降级原因。
      </p>

      <div v-else class="group-list">
        <SectionCard
          v-for="group in groups"
          :key="group.kind"
          :title="group.label"
          :description="group.description"
          :icon="group.icon"
          :data-test="`subscriptions-kind-${group.kind}`"
        >
          <p v-if="group.error" class="notice error" role="alert">
            {{ group.label }}来源降级：{{ group.error.reason }}
          </p>
          <ul v-if="group.items.length" class="item-list list-reset">
            <li
              v-for="item in group.items"
              :key="item.id"
              class="item"
              data-test="subscriptions-item"
            >
              <div class="item-head">
                <strong>{{ item.title || item.id }}</strong>
                <span class="pill" :class="{ off: !item.enabled }">
                  {{ item.enabled ? '启用' : '停用' }}
                </span>
              </div>
              <dl class="item-meta">
                <div>
                  <dt>范围</dt>
                  <dd>{{ scopeText(item.scope) }}</dd>
                </div>
                <div>
                  <dt>下次推送</dt>
                  <dd>{{ formatTime(item.next_due) }}</dd>
                </div>
                <div>
                  <dt>最近投递</dt>
                  <dd>{{ formatTime(item.last_delivery) }}</dd>
                </div>
                <div v-if="item.failure">
                  <dt>异常</dt>
                  <dd class="failure">{{ item.failure }}</dd>
                </div>
              </dl>
              <a
                v-if="item.source_url"
                class="source-link"
                :href="item.source_url"
                target="_blank"
                rel="noopener noreferrer"
                data-test="subscriptions-source"
              >
                查看来源
              </a>
            </li>
          </ul>
          <p v-else class="hint">该来源当前没有条目。</p>
        </SectionCard>
      </div>
    </SectionCard>

    <SectionCard
      title="AI 摘要"
      description="3–5 条要点和一段总结；附来源、生成时间与模型。模型失败时降级为原文列表。"
      icon="✧"
    >
      <template #actions>
        <AppButton
          size="sm"
          :disabled="summaryBusy || summaryLoading"
          aria-label="刷新 AI 摘要"
          data-test="subscriptions-refresh-summary"
          @click="refreshSummary"
        >
          {{ summaryBusy ? '生成中…' : '刷新摘要' }}
        </AppButton>
      </template>

      <p
        v-if="summaryLoading"
        class="notice"
        role="status"
        data-test="subscriptions-summary-loading"
      >
        正在生成订阅摘要…
      </p>
      <div
        v-else-if="summaryError"
        class="notice error"
        role="alert"
        data-test="subscriptions-summary-error"
      >
        <span>摘要加载失败：{{ summaryError }}</span>
        <AppButton size="sm" @click="loadSummary">重试</AppButton>
      </div>
      <p
        v-if="refreshError"
        class="notice error"
        role="alert"
        data-test="subscriptions-refresh-error"
      >
        摘要刷新失败：{{ refreshError }}
      </p>

      <template v-if="summary">
        <p v-if="summary.warning" class="notice" role="status">
          {{ summary.warning }}
        </p>
        <p v-if="summary.baseline" class="notice" data-test="subscriptions-baseline">
          已建立首次接入基线：历史条目不会被视为新增内容。
        </p>
        <p
          v-if="summary.fallback"
          class="notice error"
          role="alert"
          data-test="subscriptions-fallback"
        >
          {{ summary.error || 'AI 摘要暂不可用，已降级为原文列表。' }}
        </p>

        <ul
          v-if="summary.bullets.length"
          class="bullets"
          data-test="subscriptions-summary-bullets"
        >
          <li v-for="(bullet, index) in summary.bullets" :key="index">{{ bullet }}</li>
        </ul>
        <p
          v-if="summary.paragraph"
          class="paragraph"
          data-test="subscriptions-summary-paragraph"
        >
          {{ summary.paragraph }}
        </p>

        <p class="meta-line" data-test="subscriptions-summary-meta">
          <span>生成于 {{ formatTime(summary.generated_at) }}</span>
          <span>模型：{{ summary.model || '未使用模型' }}</span>
          <span v-if="summary.cached">来自缓存</span>
          <span v-if="summary.new_ids.length">新增 {{ summary.new_ids.length }} 条</span>
          <span v-if="summary.items_truncated">条目过多，摘要仅覆盖前 200 条</span>
        </p>

        <div
          v-if="summary.sources.length"
          class="summary-sources"
          data-test="subscriptions-summary-sources"
        >
          <span class="summary-sources-label">来源</span>
          <template v-for="source in summary.sources" :key="source.id">
            <a
              v-if="source.source_url"
              :href="source.source_url"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ source.title || source.id }}
            </a>
            <span v-else>{{ source.title || source.id }}</span>
          </template>
        </div>
      </template>
    </SectionCard>
  </section>
</template>

<style scoped>
.subscriptions-page {
  display: grid;
  gap: var(--gap-card);
}

.overview-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.overview-actions .btn {
  text-decoration: none;
}

.game-manage-link {
  margin: 0;
  color: var(--text-6);
  font-size: var(--fs-13);
}

.game-manage-link a {
  color: var(--accent);
}

.group-list {
  display: grid;
  gap: var(--gap-grid);
}

.group-list > .card {
  margin-top: 0;
}

.notice {
  margin: 0 0 12px;
}

.notice.error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.degraded-list {
  margin: 8px 0 0;
  padding-left: 20px;
}

.item-list {
  display: grid;
  gap: 10px;
}

.item {
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2, transparent);
}

.item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.item-head strong {
  overflow-wrap: anywhere;
}

.pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--accent-soft, rgba(80, 160, 255, 0.16));
  color: var(--accent, inherit);
}

.pill.off {
  background: var(--danger-bg, rgba(220, 80, 80, 0.16));
  color: var(--danger, inherit);
}

.item-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px 18px;
  margin: 10px 0 0;
}

.item-meta div {
  min-width: 0;
}

.item-meta dt {
  font-size: 12px;
  opacity: 0.75;
}

.item-meta dd {
  margin: 2px 0 0;
  overflow-wrap: anywhere;
}

.item-meta .failure {
  color: var(--danger, #b44545);
}

.source-link {
  display: inline-block;
  margin-top: 8px;
  font-size: 13px;
}

.bullets {
  margin: 12px 0;
  padding-left: 22px;
  display: grid;
  gap: 6px;
}

.paragraph {
  margin: 0 0 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.meta-line {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 0 0 10px;
  font-size: 12px;
  opacity: 0.85;
}

.summary-sources {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  font-size: 13px;
}

.summary-sources-label {
  font-weight: 600;
}

.summary-sources a {
  overflow-wrap: anywhere;
}

.hint {
  margin: 0;
  overflow-wrap: anywhere;
}

@media (max-width: 640px) {
  .item-meta {
    grid-template-columns: 1fr;
  }
}
</style>
