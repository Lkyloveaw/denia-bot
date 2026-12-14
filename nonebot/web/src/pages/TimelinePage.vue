<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useApi } from '../api/useApi'
import type { TimelineItem, TimelineResponse, TimelineSourceError } from '../api/types'
import AppButton from '../components/ui/AppButton.vue'
import AppField from '../components/ui/AppField.vue'
import EmptyState from '../components/ui/EmptyState.vue'
import Listbox from '../components/ui/Listbox.vue'
import SectionCard from '../components/ui/SectionCard.vue'
import StatusDot from '../components/ui/StatusDot.vue'
import type { ListboxOption } from '../components/ui/types'

type Filters = {
  source: string
  account: string
  session: string
  since: string
  until: string
}

type DeliveryTone = 'good' | 'warn' | 'bad' | 'unknown'

const SOURCE_OPTIONS: ListboxOption[] = [
  { value: '', label: '全部来源' },
  { value: 'bilibili', label: 'B 站动态' },
  { value: 'game_event', label: '游戏活动' },
]
const SOURCE_LABELS: Record<string, string> = {
  bilibili: 'B 站动态',
  game_event: '游戏活动',
}
const DELIVERY_LABELS: Record<string, string> = {
  sent: '已投递',
  delivered: '已投递',
  success: '已投递',
  ok: '已投递',
  pending: '待投递',
  queued: '待投递',
  retry: '等待重试',
  sending: '投递中',
  partial: '部分投递',
  failed: '投递失败',
  error: '投递失败',
  unknown: '状态未知',
  skipped: '已跳过',
  blocked: '已阻断',
}
const EMPTY_FILTERS: Filters = { source: '', account: '', session: '', since: '', until: '' }

const api = useApi()
const draft = reactive<Filters>({ ...EMPTY_FILTERS })
const applied = ref<Filters>({ ...EMPTY_FILTERS })
const items = ref<TimelineItem[]>([])
const nextCursor = ref<string | null>(null)
const hasMore = ref(false)
const generatedAt = ref<string | number | null>(null)
const sourceErrors = ref<TimelineSourceError[]>([])
const loading = ref(true)
const loadingMore = ref(false)
const error = ref('')
let failedMore = false
let firstController: AbortController | null = null
let moreController: AbortController | null = null

const showMore = computed(
  () => hasMore.value && nextCursor.value !== null && !loading.value,
)
const isEmpty = computed(() => !loading.value && !error.value && items.value.length === 0)
const emptyDescription = computed(() =>
  sourceErrors.value.length
    ? '部分来源暂不可用，其他来源暂时没有条目；可查看上方提示后重试。'
    : '订阅来源产生内容后会出现在这里；也可以调整筛选条件后重试。',
)

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function safeUrl(value: string | null | undefined): string | null {
  const url = (value ?? '').trim()
  return /^https?:\/\/[^\s]+$/i.test(url) ? url : null
}

function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? source
}

function itemTitle(item: TimelineItem): string {
  return item.title?.trim() || '未命名条目'
}

function accountText(item: TimelineItem): string {
  const name = item.account_name?.trim()
  if (name) return name
  const id = item.account_id
  return id === null || id === undefined || id === '' ? '未知账号' : String(id)
}

function deliveryLabel(status: string | null): string {
  if (!status) return '投递状态未知'
  const key = status.trim().toLowerCase()
  return DELIVERY_LABELS[key] ?? status
}

function deliveryTone(status: string | null): DeliveryTone {
  const key = (status ?? '').trim().toLowerCase()
  if (['sent', 'delivered', 'success', 'ok'].includes(key)) return 'good'
  if (
    ['pending', 'queued', 'retry', 'sending', 'partial', 'skipped', 'blocked'].includes(key)
  ) {
    return 'warn'
  }
  if (['failed', 'error'].includes(key)) return 'bad'
  return 'unknown'
}

function toDate(value: string | number | null | undefined): Date | null {
  if (value === null || value === undefined) return null
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || value <= 0) return null
    return new Date(value < 1_000_000_000_000 ? value * 1000 : value)
  }
  const raw = value.trim()
  if (!raw) return null
  if (/^\d+(\.\d+)?$/.test(raw)) {
    const numeric = Number(raw)
    if (!Number.isFinite(numeric) || numeric <= 0) return null
    return new Date(numeric < 1_000_000_000_000 ? numeric * 1000 : numeric)
  }
  const date = new Date(raw)
  return Number.isNaN(date.getTime()) ? null : date
}

function moment(value: string | number | null | undefined): string {
  const date = toDate(value)
  return date ? date.toLocaleString('zh-CN', { hour12: false }) : ''
}

function isSourceError(value: unknown): value is TimelineSourceError {
  if (typeof value !== 'object' || value === null) return false
  const record = value as Record<string, unknown>
  return typeof record.source === 'string' && typeof record.reason === 'string'
}

function normalizeErrors(value: unknown): TimelineSourceError[] {
  return Array.isArray(value) ? value.filter(isSourceError) : []
}

function mergeItems(existing: TimelineItem[], incoming: TimelineItem[]): TimelineItem[] {
  const seen = new Set(existing.map((item) => item.id))
  const merged = [...existing]
  for (const item of incoming) {
    if (!seen.has(item.id)) {
      seen.add(item.id)
      merged.push(item)
    }
  }
  return merged
}

function buildUrl(filters: Filters, cursor: string | null): string {
  const params = new URLSearchParams()
  if (filters.source) params.set('source', filters.source)
  const account = filters.account.trim()
  if (account) params.set('account', account)
  const session = filters.session.trim()
  if (session) params.set('session', session)
  const since = filters.since.trim()
  if (since) params.set('since', since)
  const until = filters.until.trim()
  if (until) params.set('until', until)
  if (cursor) params.set('cursor', cursor)
  const query = params.toString()
  return query ? `/api/timeline?${query}` : '/api/timeline'
}

function applyResponse(data: TimelineResponse, append: boolean): void {
  const incoming = Array.isArray(data?.items) ? data.items : []
  items.value = append ? mergeItems(items.value, incoming) : mergeItems([], incoming)
  nextCursor.value =
    typeof data?.next_cursor === 'string' && data.next_cursor ? data.next_cursor : null
  hasMore.value = nextCursor.value !== null && data?.has_more !== false
  generatedAt.value = data?.generated_at ?? null
  sourceErrors.value = normalizeErrors(data?.errors)
}

function cancelFirst(): void {
  firstController?.abort()
  firstController = null
}

function cancelMore(): void {
  moreController?.abort()
  moreController = null
}

async function loadFirst(): Promise<void> {
  cancelFirst()
  cancelMore()
  loadingMore.value = false
  const current = new AbortController()
  firstController = current
  loading.value = true
  error.value = ''
  failedMore = false
  try {
    const data = await api.get<TimelineResponse>(buildUrl(applied.value, null), current.signal)
    if (current.signal.aborted) return
    applyResponse(data, false)
  } catch (exc) {
    if (current.signal.aborted) return
    error.value = errorText(exc, '时间线加载失败')
  } finally {
    if (firstController === current) {
      firstController = null
      loading.value = false
    }
  }
}

async function loadMore(): Promise<void> {
  const cursor = nextCursor.value
  if (!cursor || loading.value || loadingMore.value) return
  cancelMore()
  const current = new AbortController()
  moreController = current
  loadingMore.value = true
  error.value = ''
  failedMore = false
  try {
    const data = await api.get<TimelineResponse>(
      buildUrl(applied.value, cursor),
      current.signal,
    )
    if (current.signal.aborted) return
    applyResponse(data, true)
  } catch (exc) {
    if (current.signal.aborted) return
    failedMore = true
    error.value = errorText(exc, '加载更多时间线条目失败')
  } finally {
    if (moreController === current) {
      moreController = null
      loadingMore.value = false
    }
  }
}

function applyFilters(): void {
  applied.value = { ...draft }
  void loadFirst()
}

function resetFilters(): void {
  Object.assign(draft, EMPTY_FILTERS)
  applied.value = { ...EMPTY_FILTERS }
  void loadFirst()
}

function retry(): void {
  if (failedMore && nextCursor.value) void loadMore()
  else void loadFirst()
}

onMounted(() => {
  void loadFirst()
})

onBeforeUnmount(() => {
  cancelFirst()
  cancelMore()
})
</script>

<template>
  <section class="timeline-page" data-test="timeline-page">
    <SectionCard
      title="内容时间线"
      description="只读聚合 B 站动态与游戏活动；条目按时间倒序返回，筛选与分页不会改动来源数据。"
      icon="≡"
    >
      <form class="timeline-filters" @submit.prevent="applyFilters">
        <div class="field">
          <span>来源</span>
          <Listbox
            v-model="draft.source"
            :options="SOURCE_OPTIONS"
            label="来源"
            data-test="timeline-filter-source"
          />
        </div>
        <AppField id="timeline-account" label="账号" hint="按账号 ID 精确筛选">
          <input
            id="timeline-account"
            v-model="draft.account"
            type="search"
            placeholder="例如 123456"
            data-test="timeline-filter-account"
          />
        </AppField>
        <AppField id="timeline-session" label="会话" hint="格式：Bot ID:群/私聊:号码">
          <input
            id="timeline-session"
            v-model="draft.session"
            type="search"
            placeholder="例如 10001:group:123456"
            data-test="timeline-filter-session"
          />
        </AppField>
        <AppField id="timeline-since" label="起始时间">
          <input
            id="timeline-since"
            v-model="draft.since"
            type="datetime-local"
            data-test="timeline-filter-since"
          />
        </AppField>
        <AppField id="timeline-until" label="结束时间">
          <input
            id="timeline-until"
            v-model="draft.until"
            type="datetime-local"
            data-test="timeline-filter-until"
          />
        </AppField>
        <div class="filter-actions">
          <AppButton
            type="submit"
            variant="primary"
            size="sm"
            :disabled="loading"
            data-test="timeline-apply"
          >
            应用筛选
          </AppButton>
          <AppButton
            size="sm"
            :disabled="loading"
            data-test="timeline-reset"
            @click="resetFilters"
          >
            重置
          </AppButton>
        </div>
      </form>

      <div
        v-if="error"
        class="notice error timeline-notice"
        role="alert"
        data-test="timeline-error"
      >
        <span>时间线加载失败：{{ error }}</span>
        <AppButton size="sm" :disabled="loading" data-test="timeline-retry" @click="retry">
          重试
        </AppButton>
      </div>
      <div
        v-else-if="sourceErrors.length"
        class="notice error timeline-notice"
        role="alert"
        data-test="timeline-degraded"
      >
        <div>
          <strong>部分来源暂不可用，其他条目仍可查看：</strong>
          <ul class="degraded-list">
            <li v-for="(entry, index) in sourceErrors" :key="index">
              {{ sourceLabel(entry.source) }}：{{ entry.reason }}
            </li>
          </ul>
        </div>
        <AppButton size="sm" :disabled="loading" data-test="timeline-retry" @click="retry">
          重试
        </AppButton>
      </div>

      <p v-if="loading" class="notice" data-test="timeline-loading">
        正在加载时间线…
      </p>
      <EmptyState
        v-else-if="isEmpty"
        title="暂无时间线条目"
        :description="emptyDescription"
        data-test="timeline-empty"
      />

      <div v-if="items.length" class="timeline-meta">
        <span>已显示 {{ items.length }} 条</span>
        <span v-if="generatedAt">数据生成于 {{ moment(generatedAt) }}</span>
      </div>

      <ul v-if="items.length" class="timeline-list list-reset">
        <li
          v-for="item in items"
          :key="item.id"
          class="timeline-item"
          data-test="timeline-item"
        >
          <div class="timeline-item-head">
            <span class="badge source" data-test="timeline-source">
              {{ sourceLabel(item.source) }}
            </span>
            <span v-if="item.official" class="badge official" data-test="timeline-official">
              官方
            </span>
            <span class="timeline-account" data-test="timeline-account">
              <a
                v-if="safeUrl(item.account_url)"
                :href="safeUrl(item.account_url) ?? undefined"
                target="_blank"
                rel="noopener noreferrer"
                data-test="timeline-account-link"
              >
                {{ accountText(item) }}
              </a>
              <span v-else>{{ accountText(item) }}</span>
            </span>
          </div>

          <h3 class="timeline-title" data-test="timeline-title">
            <a
              v-if="safeUrl(item.url)"
              :href="safeUrl(item.url) ?? undefined"
              target="_blank"
              rel="noopener noreferrer"
              data-test="timeline-link"
            >
              {{ itemTitle(item) }}
            </a>
            <span v-else>{{ itemTitle(item) }}</span>
          </h3>
          <p
            v-if="!safeUrl(item.url)"
            class="source-unavailable"
            data-test="timeline-source-unavailable"
          >
            {{ safeUrl(item.account_url) ? '原文不可用' : '来源不可用' }}
          </p>
          <p v-if="item.excerpt" class="timeline-excerpt" data-test="timeline-excerpt">
            {{ item.excerpt }}
          </p>

          <div v-if="item.sessions?.length" class="timeline-sessions">
            <span
              v-for="(session, index) in item.sessions"
              :key="index"
              class="chip"
              data-test="timeline-session"
            >
              {{ session }}
            </span>
          </div>

          <div class="timeline-item-foot">
            <p class="timeline-time" data-test="timeline-time">
              <template v-if="item.source === 'bilibili'">
                <span>发布于 {{ moment(item.published_at) || '未知' }}</span>
              </template>
              <template v-else-if="item.source === 'game_event'">
                <span v-if="moment(item.starts_at)">开始 {{ moment(item.starts_at) }}</span>
                <span v-if="moment(item.ends_at)">结束 {{ moment(item.ends_at) }}</span>
                <span v-if="!moment(item.starts_at) && !moment(item.ends_at)">时间未知</span>
              </template>
              <template v-else>
                <span>{{ moment(item.sort_at) || '时间未知' }}</span>
              </template>
            </p>
            <StatusDot
              :tone="deliveryTone(item.delivery_status)"
              :label="deliveryLabel(item.delivery_status)"
              data-test="timeline-delivery"
            />
          </div>
        </li>
      </ul>

      <div v-if="showMore" class="timeline-more-wrap">
        <AppButton
          size="sm"
          :disabled="loadingMore"
          data-test="timeline-more"
          @click="loadMore"
        >
          {{ loadingMore ? '加载中…' : '加载更多' }}
        </AppButton>
      </div>
    </SectionCard>
  </section>
</template>

<style scoped>
.timeline-page {
  display: grid;
  gap: var(--gap-card);
}

.timeline-filters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  align-items: end;
  gap: 12px;
  margin-bottom: 16px;
}

.timeline-filters .field {
  min-width: 0;
}

.timeline-filters input {
  min-width: 0;
  max-width: 100%;
}

.filter-actions {
  display: flex;
  flex-wrap: wrap;
  align-self: end;
  gap: 8px;
}

.timeline-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 12px;
  overflow-wrap: anywhere;
}

.timeline-notice > span {
  min-width: 0;
}

.degraded-list {
  margin: 8px 0 0;
  padding-left: 20px;
  overflow-wrap: anywhere;
}

.timeline-notice > div {
  min-width: 0;
  overflow-wrap: anywhere;
}

.timeline-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 0 0 10px;
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.timeline-list {
  display: grid;
  gap: 10px;
}

.timeline-item {
  min-width: 0;
  padding: 14px 16px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2, transparent);
}

.timeline-item-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-active);
  color: var(--text-5);
  font-size: 12px;
  white-space: nowrap;
}

.badge.source {
  background: var(--accent-soft, rgba(80, 160, 255, 0.16));
  color: var(--accent, inherit);
}

.badge.official {
  background: var(--nav-active-bg);
  color: var(--ink);
}

.timeline-account {
  min-width: 0;
  color: var(--text-6);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.timeline-title {
  margin: 8px 0 0;
  font-size: var(--fs-16);
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.timeline-title a {
  color: var(--ink);
  text-decoration: none;
}

.timeline-title a:hover {
  text-decoration: underline;
}

.source-unavailable {
  margin: 4px 0 0;
  color: var(--danger, #b44545);
  font-size: var(--fs-12);
}

.timeline-excerpt {
  margin: 6px 0 0;
  color: var(--text-6);
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.timeline-sessions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.chip {
  max-width: 100%;
  padding: 2px 8px;
  border: 1px solid var(--line-soft);
  border-radius: 999px;
  background: var(--surface-3);
  color: var(--text-6);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.timeline-item-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  margin-top: 10px;
}

.timeline-time {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin: 0;
  color: var(--text-7);
  font-size: var(--fs-12);
}

.timeline-more-wrap {
  display: flex;
  justify-content: center;
  margin-top: 14px;
}

@media (max-width: 640px) {
  .timeline-filters {
    grid-template-columns: 1fr;
  }

  .filter-actions {
    width: 100%;
  }

  .timeline-item {
    padding: 12px;
  }
}
</style>
