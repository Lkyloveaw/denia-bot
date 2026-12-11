<script setup lang="ts">
import { computed, ref } from 'vue'
import { useApi } from '../../api/useApi'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import SectionCard from '../../components/ui/SectionCard.vue'

type SearchMedia = {
  available: boolean
  kind?: string
  url?: string | null
  reason?: string
  fetched_at?: number | null
  updated_at?: number | null
}

type SearchResult = {
  id: string
  title: string
  heading_path: string
  snippet: string
  score: number
  source_id: string
  source_label: string
  source_url: string | null
  source_path: string
  fetched_at: number | null
  updated_at: number | null
  category: string
  media: SearchMedia
  provenance_href: string
}

type SearchResponse = {
  available: boolean
  degraded?: boolean
  warnings?: string[]
  reason?: string
  query: string
  backend?: string
  source_count?: number
  count?: number
  results?: SearchResult[]
  took_ms?: number
  generated_at?: number
}

type SearchSource = {
  id: string
  title: string
  heading_path: string
  content: string
  truncated: boolean
  source_id: string
  source_label: string
  source_url: string | null
  source_path: string
  fetched_at: number | null
  updated_at: number | null
  category: string
  media: SearchMedia
  provenance: {
    backend?: string
    local_source?: string
    original_url?: string | null
    fetched_at?: number | null
    updated_at?: number | null
    note?: string
  }
}

type SourceResponse = { available: boolean; source: SearchSource }

const api = useApi()

const query = ref('')
const submittedQuery = ref('')
const loading = ref(false)
const searched = ref(false)
const error = ref('')
const available = ref(true)
const degradedReason = ref('')
const warnings = ref<string[]>([])
const results = ref<SearchResult[]>([])
const backend = ref('')
const sourceCount = ref<number | null>(null)

const selectedId = ref('')
const source = ref<SearchSource | null>(null)
const sourceLoading = ref(false)
const sourceError = ref('')

const inputError = computed(() =>
  [...query.value].length > 200 ? '关键词最多 200 个字符' : '',
)
const statusText = computed(() => {
  if (loading.value) return '正在检索'
  if (error.value) return '检索失败'
  if (!available.value) return '搜索源不可用'
  if (!searched.value) return '尚未检索'
  return `找到 ${results.value.length} 条结果`
})

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function formatTime(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return '时间未知'
  const date = new Date(value > 1e12 ? value : value * 1000)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function formatScore(value: number): string {
  return Number.isFinite(value) ? value.toFixed(2) : '0.00'
}

function mediaLabel(media: SearchMedia): string {
  if (media.kind === 'image') return '图片'
  if (media.kind === 'video') return '视频'
  return '媒体'
}

async function submit(): Promise<void> {
  if (loading.value) return
  const text = query.value.trim()
  if (!text) {
    error.value = '请输入搜索关键词'
    return
  }
  if ([...text].length > 200) {
    error.value = '关键词最多 200 个字符'
    return
  }
  loading.value = true
  error.value = ''
  source.value = null
  sourceError.value = ''
  selectedId.value = ''
  try {
    const data = await api.get<SearchResponse>(
      `/api/search?q=${encodeURIComponent(text)}&limit=10`,
    )
    submittedQuery.value = typeof data.query === 'string' && data.query ? data.query : text
    available.value = data.available !== false
    degradedReason.value = available.value ? '' : data.reason || '搜索源暂时不可用'
    warnings.value = Array.isArray(data.warnings) ? data.warnings.filter((item) => typeof item === 'string') : []
    results.value = Array.isArray(data.results) ? data.results : []
    backend.value = typeof data.backend === 'string' ? data.backend : ''
    sourceCount.value = typeof data.source_count === 'number' ? data.source_count : null
  } catch (exc) {
    error.value = errorText(exc, '搜索失败，请稍后重试')
    available.value = true
    degradedReason.value = ''
    warnings.value = []
    results.value = []
  } finally {
    searched.value = true
    loading.value = false
  }
}

async function openSource(result: SearchResult): Promise<void> {
  selectedId.value = result.id
  sourceLoading.value = true
  sourceError.value = ''
  source.value = null
  try {
    const data = await api.get<SourceResponse>(
      `/api/search/source?id=${encodeURIComponent(result.id)}`,
    )
    source.value = data.source ?? null
    if (!source.value) sourceError.value = '来源不存在'
  } catch (exc) {
    sourceError.value = errorText(exc, '来源加载失败')
  } finally {
    sourceLoading.value = false
  }
}

function clearSource(): void {
  selectedId.value = ''
  source.value = null
  sourceError.value = ''
}
</script>

<template>
  <div class="search-page" data-test="search-page">
    <SectionCard
      title="搜索与溯源"
      description="只读检索本地知识库；每条结果都带来源、更新时间与相关度，不编造缺失信息。"
      icon="⌕"
    >
      <form class="search-form" role="search" @submit.prevent="submit">
        <AppField
          id="search-query"
          label="搜索关键词"
          :error="inputError"
          hint="1–200 个字符；最多返回 10 条结果"
        >
          <input
            id="search-query"
            v-model="query"
            type="search"
            maxlength="200"
            autocomplete="off"
            placeholder="例如：达妮娅的生日、.moe"
            data-test="search-input"
          />
        </AppField>
        <div class="search-actions">
          <AppButton type="submit" variant="primary" :disabled="loading" data-test="search-submit">
            {{ loading ? '检索中…' : '搜索' }}
          </AppButton>
          <span class="text-hint" role="status" aria-live="polite" data-test="search-status">
            {{ statusText }}
          </span>
        </div>
      </form>

      <p v-if="loading" class="notice" data-test="search-loading" role="status">正在检索本地知识库…</p>
      <p v-else-if="error" class="notice error" data-test="search-error" role="alert">{{ error }}</p>
      <div
        v-else-if="searched && !available"
        class="notice"
        data-test="search-unavailable"
        role="status"
      >
        搜索源暂不可用：{{ degradedReason }}。没有返回结果，也不会编造资料。
      </div>

      <ul
        v-if="searched && available && warnings.length"
        class="search-warnings list-reset"
        data-test="search-warnings"
      >
        <li v-for="warning in warnings" :key="warning" class="text-hint">{{ warning }}</li>
      </ul>

      <div v-if="searched && available" class="search-summary text-hint">
        <span v-if="submittedQuery">「{{ submittedQuery }}」</span>
        <span v-if="backend">后端：{{ backend }}</span>
        <span v-if="sourceCount !== null">本地来源：{{ sourceCount }} 个</span>
      </div>

      <EmptyState
        v-if="searched && available && !loading && !error && results.length === 0"
        data-test="search-empty"
        title="没有找到结果"
        description="换一个关键词再试；没有结果时不会生成内容。"
      />

      <ol v-if="available && results.length" class="search-results list-reset" data-test="search-results">
        <li
          v-for="(result, index) in results"
          :key="result.id"
          class="search-result"
          data-test="search-result"
        >
          <div class="search-result-head">
            <span class="search-index" aria-hidden="true">{{ index + 1 }}</span>
            <h3>{{ result.title }}</h3>
            <span class="search-score" data-test="search-score">相关度 {{ formatScore(result.score) }}</span>
          </div>
          <p
            v-if="result.heading_path && result.heading_path !== result.title"
            class="text-hint"
            data-test="search-heading-path"
          >{{ result.heading_path }}</p>
          <p class="search-snippet" data-test="search-snippet">{{ result.snippet }}</p>
          <div class="search-meta">
            <span data-test="search-source-label">{{ result.source_label }}</span>
            <span v-if="result.category">· {{ result.category }}</span>
            <time :datetime="result.updated_at ? new Date(result.updated_at * 1000).toISOString() : undefined">
              更新于 {{ formatTime(result.updated_at) }}
            </time>
          </div>
          <div class="search-result-actions">
            <a
              v-if="result.source_url"
              :href="result.source_url || '#'"
              target="_blank"
              rel="noopener noreferrer"
              data-test="search-source-link"
            >打开原始来源</a>
            <AppButton
              size="sm"
              variant="ghost"
              data-test="search-source-open"
              @click="openSource(result)"
            >
              查看溯源
            </AppButton>
          </div>
        </li>
      </ol>
    </SectionCard>

    <SectionCard
      v-if="selectedId"
      title="来源溯源"
      description="原始链接、本地来源与抓取/更新时间。"
      icon="ⓘ"
    >
      <div data-test="search-source-panel" aria-live="polite">
        <p v-if="sourceLoading" class="notice" data-test="search-source-loading" role="status">
          正在读取来源信息…
        </p>
        <p v-else-if="sourceError" class="notice error" data-test="search-source-error" role="alert">
          {{ sourceError }}
        </p>
        <template v-else-if="source">
          <div class="source-head">
            <h3>{{ source.title }}</h3>
            <AppButton size="sm" variant="ghost" data-test="search-source-close" @click="clearSource">
              关闭
            </AppButton>
          </div>
          <p v-if="source.heading_path" class="text-hint" data-test="search-source-path">
            {{ source.heading_path }}
          </p>
          <dl class="source-facts">
            <dt>本地来源</dt>
            <dd data-test="search-source-local">{{ source.source_label }}</dd>
            <dt>原始链接</dt>
            <dd>
              <a
                v-if="source.source_url"
                :href="source.source_url || '#'"
                target="_blank"
                rel="noopener noreferrer"
                data-test="search-source-url"
              >{{ source.source_url }}</a>
              <span v-else class="text-hint" data-test="search-source-url-missing">来源未记录原始链接</span>
            </dd>
            <dt>抓取 / 更新时间</dt>
            <dd data-test="search-source-times">
              {{ formatTime(source.provenance.fetched_at ?? source.fetched_at) }} /
              {{ formatTime(source.updated_at) }}
            </dd>
            <dt>媒体溯源</dt>
            <dd data-test="search-source-media">
              <a
                v-if="source.media.available && source.media.url"
                :href="source.media.url || '#'"
                target="_blank"
                rel="noopener noreferrer"
              >{{ mediaLabel(source.media) }}来源</a>
              <span v-else class="text-hint">
                {{ source.media.reason || '来源未提供图片或视频元数据' }}
              </span>
            </dd>
          </dl>
          <p v-if="source.provenance.note" class="text-hint" data-test="search-source-note">
            {{ source.provenance.note }}
          </p>
          <pre class="source-content" data-test="search-source-content">{{ source.content }}</pre>
          <p v-if="source.truncated" class="text-hint">内容较长，仅显示前 6000 字。</p>
        </template>
      </div>
    </SectionCard>
  </div>
</template>

<style scoped>
.search-page {
  display: grid;
  gap: var(--gap-card);
  min-width: 0;
}

.search-form {
  display: grid;
  gap: 12px;
}

.search-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.search-warnings,
.search-summary {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 14px;
}

.search-results {
  display: grid;
  gap: 10px;
  margin-top: 18px;
}

.search-result {
  padding: 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
  min-width: 0;
}

.search-result-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.search-result-head h3,
.source-head h3 {
  margin: 0;
  font-size: var(--fs-15);
  overflow-wrap: anywhere;
}

.search-index {
  font-variant-numeric: tabular-nums;
  color: var(--text-8);
}

.search-score {
  margin-left: auto;
  color: var(--text-8);
  font-size: var(--fs-12);
  font-variant-numeric: tabular-nums;
}

.search-snippet {
  margin: 8px 0;
  color: var(--text-5);
  overflow-wrap: anywhere;
}

.search-meta {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--text-8);
  font-size: var(--fs-12);
}

.search-result-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.source-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.source-facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 8px 16px;
  margin: 14px 0;
}

.source-facts dt {
  color: var(--text-8);
}

.source-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.source-content {
  max-height: 420px;
  overflow: auto;
  padding: 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
  color: var(--ink);
  font-size: var(--fs-13);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
