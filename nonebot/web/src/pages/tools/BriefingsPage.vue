<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

type FormTarget = { kind: string; id: string }
type FormSettings = {
  enabled: boolean
  morning_time: string
  evening_time: string
  weekly_day: number
  weekly_time: string
  quiet_start: string
  quiet_end: string
  targets: FormTarget[]
  include_kinds: string[]
}
type LastSend = {
  last_key: string | null
  last_status: string | null
  last_at: string | null
  last_error: string | null
  baseline_at: string | null
}
type BriefSource = {
  id: string
  kind: string
  title: string | null
  source_url: string | null
}
type BriefError = { kind: string; reason: string }
type Brief = {
  period: string
  period_key: string
  title: string
  generated_at: string
  model: string | null
  bullets: string[]
  paragraph: string
  fallback: boolean
  error: string | null
  sources: BriefSource[]
  items_truncated: boolean
  errors: BriefError[]
  new_ids: string[]
  baseline: boolean
  warning: string | null
  targets: FormTarget[]
  quiet: boolean
  enabled: boolean
  next_due_at: string
  would_send: boolean
}

const PERIODS = ['morning', 'evening', 'weekly'] as const
const PERIOD_LABELS: Record<string, string> = {
  morning: '早间简报',
  evening: '晚间简报',
  weekly: '每周回顾',
}
const STATUS_LABELS: Record<string, string> = {
  sending: '发送中',
  sent: '已发送',
  fallback: '已发送（AI 降级）',
  partial: '部分发送',
  failed: '发送失败',
  skipped_quiet: '静默跳过',
  skipped_stale: '过期跳过',
}
const KIND_META = [
  { kind: 'weather', label: '天气推送', icon: '☀' },
  { kind: 'bilibili', label: 'B站动态', icon: '◈' },
  { kind: 'game_event', label: '游戏活动', icon: '◆' },
  { kind: 'epic_free', label: 'Epic 免费游戏', icon: '◇' },
  { kind: 'disaster', label: '灾害预警', icon: '⚠' },
] as const
const ALL_KINDS = KIND_META.map((entry) => entry.kind)
const TARGET_KIND_OPTIONS: ListboxOption[] = [
  { value: 'group', label: '群聊', description: '发送到群号' },
  { value: 'private', label: '私聊', description: '发送到 QQ 号' },
]
const WEEKDAY_OPTIONS: ListboxOption[] = [
  { value: '1', label: '周一' },
  { value: '2', label: '周二' },
  { value: '3', label: '周三' },
  { value: '4', label: '周四' },
  { value: '5', label: '周五' },
  { value: '6', label: '周六' },
  { value: '7', label: '周日' },
]

function defaultSettings(): FormSettings {
  return {
    enabled: false,
    morning_time: '08:00',
    evening_time: '20:00',
    weekly_day: 7,
    weekly_time: '20:30',
    quiet_start: '23:00',
    quiet_end: '08:00',
    targets: [],
    include_kinds: [...ALL_KINDS],
  }
}

function emptyLastSend(): LastSend {
  return {
    last_key: null,
    last_status: null,
    last_at: null,
    last_error: null,
    baseline_at: null,
  }
}

const form = ref<FormSettings>(defaultSettings())
const lastSends = ref<Record<string, LastSend>>({})
const preview = ref<Brief | null>(null)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const saveError = ref('')
const saveMessage = ref('')
const previewLoading = ref(true)
const previewError = ref('')
const sending = ref(false)
const sendError = ref('')

const weeklyDayValue = computed({
  get: () => String(form.value.weekly_day),
  set: (value: string) => {
    const day = Number(value)
    form.value.weekly_day = Number.isFinite(day) && day >= 1 && day <= 7 ? day : 7
  },
})

const targetSummary = computed(
  () => `${form.value.targets.length} 个发送目标`,
)
const previewTargetSummary = computed(
  () => `${preview.value?.targets.length ?? 0} 个目标`,
)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function clock(value: unknown, fallback: string): string {
  const raw = text(value)
  return /^\d{2}:\d{2}$/.test(raw) ? raw : fallback
}

function parseTarget(value: unknown): FormTarget | null {
  if (!isRecord(value)) return null
  const kind = text(value.kind)
  const id = text(value.id)
  if (kind !== 'group' && kind !== 'private') return null
  if (!/^[1-9]\d{0,19}$/.test(id)) return null
  return { kind, id }
}

function parseSettings(value: unknown): FormSettings {
  const fallback = defaultSettings()
  if (!isRecord(value)) return fallback
  const targets = Array.isArray(value.targets)
    ? value.targets
        .map(parseTarget)
        .filter((target): target is FormTarget => target !== null)
    : []
  const includeKinds = Array.isArray(value.include_kinds)
    ? value.include_kinds
        .filter((kind): kind is string => typeof kind === 'string')
        .filter((kind) => ALL_KINDS.includes(kind as (typeof ALL_KINDS)[number]))
    : [...ALL_KINDS]
  const weeklyDay = Number(value.weekly_day)
  return {
    enabled: value.enabled === true,
    morning_time: clock(value.morning_time, fallback.morning_time),
    evening_time: clock(value.evening_time, fallback.evening_time),
    weekly_day: Number.isInteger(weeklyDay) && weeklyDay >= 1 && weeklyDay <= 7
      ? weeklyDay
      : fallback.weekly_day,
    weekly_time: clock(value.weekly_time, fallback.weekly_time),
    quiet_start: clock(value.quiet_start, fallback.quiet_start),
    quiet_end: clock(value.quiet_end, fallback.quiet_end),
    targets,
    include_kinds: includeKinds.length ? includeKinds : [...ALL_KINDS],
  }
}

function parseLastSend(value: unknown): LastSend {
  if (!isRecord(value)) return emptyLastSend()
  return {
    last_key: text(value.last_key) || null,
    last_status: text(value.last_status) || null,
    last_at: text(value.last_at) || null,
    last_error: text(value.last_error) || null,
    baseline_at: text(value.baseline_at) || null,
  }
}

function parseLastSends(value: unknown): Record<string, LastSend> {
  const result: Record<string, LastSend> = {}
  for (const period of PERIODS) {
    result[period] = isRecord(value) ? parseLastSend(value[period]) : emptyLastSend()
  }
  return result
}

function parseBriefSource(value: unknown): BriefSource | null {
  if (!isRecord(value)) return null
  const id = text(value.id)
  const kind = text(value.kind)
  if (!id || !kind) return null
  const url = text(value.source_url)
  return {
    id,
    kind,
    title: text(value.title) || null,
    source_url: /^https?:\/\/[^\s]+$/i.test(url) ? url : null,
  }
}

function parseBriefError(value: unknown): BriefError | null {
  if (!isRecord(value)) return null
  const kind = text(value.kind)
  const reason = text(value.reason)
  return kind && reason ? { kind, reason } : null
}

function parseBrief(value: unknown): Brief {
  if (!isRecord(value)) throw new Error('简报预览格式无效')
  const bullets = Array.isArray(value.bullets)
    ? value.bullets.filter((item): item is string => typeof item === 'string')
    : []
  const sources = Array.isArray(value.sources)
    ? value.sources
        .map(parseBriefSource)
        .filter((source): source is BriefSource => source !== null)
    : []
  const errors = Array.isArray(value.errors)
    ? value.errors
        .map(parseBriefError)
        .filter((error): error is BriefError => error !== null)
    : []
  const targets = Array.isArray(value.targets)
    ? value.targets
        .map(parseTarget)
        .filter((target): target is FormTarget => target !== null)
    : []
  const newIds = Array.isArray(value.new_ids)
    ? value.new_ids.filter((item): item is string => typeof item === 'string')
    : []
  return {
    period: text(value.period) || 'morning',
    period_key: text(value.period_key),
    title: text(value.title) || '简报',
    generated_at: text(value.generated_at),
    model: text(value.model) || null,
    bullets,
    paragraph: text(value.paragraph),
    fallback: value.fallback === true,
    error: text(value.error) || null,
    sources,
    items_truncated: value.items_truncated === true,
    errors,
    new_ids: newIds,
    baseline: value.baseline === true,
    warning: text(value.warning) || null,
    targets,
    quiet: value.quiet === true,
    enabled: value.enabled === true,
    next_due_at: text(value.next_due_at),
    would_send: value.would_send === true,
  }
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function periodLabel(period: string): string {
  return PERIOD_LABELS[period] ?? period
}

function kindLabel(kind: string): string {
  return KIND_META.find((entry) => entry.kind === kind)?.label ?? kind
}

function statusLabel(status: string | null): string {
  return status ? STATUS_LABELS[status] ?? status : '尚未发送'
}

function formatTime(value: string | null): string {
  if (!value) return '未知'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function validateForm(): string {
  const times = [
    form.value.morning_time,
    form.value.evening_time,
    form.value.weekly_time,
    form.value.quiet_start,
    form.value.quiet_end,
  ]
  if (times.some((value) => !/^\d{2}:\d{2}$/.test(value))) {
    return '时间须为 HH:MM 格式'
  }
  if (form.value.weekly_day < 1 || form.value.weekly_day > 7) {
    return '每周回顾日期须为周一至周日'
  }
  if (!form.value.include_kinds.length) {
    return '至少选择一个包含来源'
  }
  for (const target of form.value.targets) {
    if (target.kind !== 'group' && target.kind !== 'private') {
      return '发送目标类型无效'
    }
    if (!/^[1-9]\d{0,19}$/.test(target.id.trim())) {
      return '发送目标账号须为 1–20 位正十进制数字'
    }
  }
  return ''
}

async function loadSettings(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const data = await api.get<Record<string, unknown>>('/api/briefings/settings')
    form.value = parseSettings(data.settings)
    lastSends.value = parseLastSends(data.last_sends)
  } catch (exc) {
    loadError.value = errorText(exc, '简报设置加载失败')
  } finally {
    loading.value = false
  }
}

async function loadPreview(): Promise<void> {
  previewLoading.value = true
  previewError.value = ''
  sendError.value = ''
  try {
    const data = await api.get<unknown>('/api/briefings/preview')
    preview.value = parseBrief(data)
  } catch (exc) {
    previewError.value = errorText(exc, '简报预览加载失败')
  } finally {
    previewLoading.value = false
  }
}

async function saveSettings(): Promise<void> {
  saveError.value = ''
  saveMessage.value = ''
  const problem = validateForm()
  if (problem) {
    saveError.value = problem
    return
  }
  saving.value = true
  try {
    const data = await api.post<Record<string, unknown>>('/api/briefings/settings', {
      settings: {
        enabled: form.value.enabled,
        morning_time: form.value.morning_time,
        evening_time: form.value.evening_time,
        weekly_day: form.value.weekly_day,
        weekly_time: form.value.weekly_time,
        quiet_start: form.value.quiet_start,
        quiet_end: form.value.quiet_end,
        targets: form.value.targets.map((target) => ({
          kind: target.kind,
          id: target.id.trim(),
        })),
        include_kinds: [...form.value.include_kinds],
      },
    })
    form.value = parseSettings(data.settings)
    if (isRecord(data.last_sends)) {
      lastSends.value = parseLastSends(data.last_sends)
    }
    saveMessage.value = '简报设置已保存'
    toast.push('简报设置已保存', 'success')
    void loadPreview()
  } catch (exc) {
    saveError.value = errorText(exc, '简报设置保存失败')
  } finally {
    saving.value = false
  }
}

function addTarget(): void {
  form.value.targets.push({ kind: 'group', id: '' })
}

function removeTarget(index: number): void {
  form.value.targets.splice(index, 1)
}

async function sendOnce(): Promise<void> {
  const current = preview.value
  if (!current) return
  sendError.value = ''
  const confirmed = await ask({
    title: '立即发送一次',
    message: `将立即向 ${previewTargetSummary.value}发送「${current.title}」，不等定时任务。`,
    confirmText: '发送',
  })
  if (!confirmed) return
  sending.value = true
  try {
    await api.post<Record<string, unknown>>('/api/briefings/send', {
      kind: current.period,
      confirm: true,
    })
    toast.push('已排队，机器人将在下一轮检查时发送', 'success')
  } catch (exc) {
    sendError.value = errorText(exc, '简报发送请求失败')
  } finally {
    sending.value = false
  }
}

function refreshAll(): void {
  void Promise.all([loadSettings(), loadPreview()])
}

onMounted(() => {
  refreshAll()
})
</script>

<template>
  <section class="briefings-page" data-test="briefings-page">
    <div v-if="loadError" class="notice error" role="alert" data-test="briefings-load-error">
      <span>简报设置加载失败：{{ loadError }}</span>
      <AppButton size="sm" :disabled="loading" @click="loadSettings">重试</AppButton>
    </div>

    <SectionCard
      title="定时简报"
      description="早间、晚间与每周回顾共用订阅来源；首次运行只建立基线，不把历史条目当作新增。"
      icon="▤"
    >
      <template #actions>
        <AppButton
          size="sm"
          :disabled="loading || saving"
          data-test="briefings-refresh"
          @click="refreshAll"
        >
          刷新
        </AppButton>
      </template>

      <p v-if="loading" class="notice" data-test="briefings-loading">正在读取简报设置…</p>
      <form v-else class="briefing-form" @submit.prevent="saveSettings">
        <div class="form-grid">
          <div class="switch-row" data-test="briefings-enabled">
            <AppSwitch v-model="form.enabled" label="启用定时简报" />
            <small>关闭后定时任务不发送；面板仍可预览和手动发送一次。</small>
          </div>

          <AppField id="briefing-morning-time" label="早间简报时间" hint="每天，HH:MM">
            <input
              id="briefing-morning-time"
              v-model="form.morning_time"
              type="time"
              data-test="briefings-morning-time"
            />
          </AppField>

          <AppField id="briefing-evening-time" label="晚间简报时间" hint="每天，HH:MM">
            <input
              id="briefing-evening-time"
              v-model="form.evening_time"
              type="time"
              data-test="briefings-evening-time"
            />
          </AppField>

          <AppField id="briefing-weekly-day" label="每周回顾日期">
            <Listbox
              v-model="weeklyDayValue"
              :options="WEEKDAY_OPTIONS"
              label="每周回顾日期"
              data-test="briefings-weekly-day"
            />
          </AppField>

          <AppField id="briefing-weekly-time" label="每周回顾时间" hint="所选日期，HH:MM">
            <input
              id="briefing-weekly-time"
              v-model="form.weekly_time"
              type="time"
              data-test="briefings-weekly-time"
            />
          </AppField>

          <AppField id="briefing-quiet-start" label="静默开始" hint="静默时段内跳过，不补发">
            <input
              id="briefing-quiet-start"
              v-model="form.quiet_start"
              type="time"
              data-test="briefings-quiet-start"
            />
          </AppField>

          <AppField id="briefing-quiet-end" label="静默结束" hint="与开始相同表示不设静默">
            <input
              id="briefing-quiet-end"
              v-model="form.quiet_end"
              type="time"
              data-test="briefings-quiet-end"
            />
          </AppField>
        </div>

        <div class="block">
          <div class="block-head">
            <div>
              <h3>发送目标</h3>
              <p class="hint">{{ targetSummary }}；只发送到已配置的群或私聊。</p>
            </div>
            <AppButton size="sm" data-test="briefings-target-add" @click="addTarget">
              添加目标
            </AppButton>
          </div>
          <div v-if="form.targets.length" class="target-list" data-test="briefings-targets">
            <div
              v-for="(target, index) in form.targets"
              :key="index"
              class="target-row"
              data-test="briefings-target"
            >
              <Listbox
                v-model="target.kind"
                :options="TARGET_KIND_OPTIONS"
                label="目标类型"
              />
              <input
                v-model="target.id"
                class="field-control"
                inputmode="numeric"
                autocomplete="off"
                placeholder="群号 / QQ 号"
                :aria-label="`目标账号 ${index + 1}`"
                data-test="briefings-target-id"
              />
              <AppButton
                size="sm"
                variant="ghost"
                :aria-label="`移除目标 ${index + 1}`"
                data-test="briefings-target-remove"
                @click="removeTarget(index)"
              >
                移除
              </AppButton>
            </div>
          </div>
          <p v-else class="notice" data-test="briefings-targets-empty">
            还没有发送目标。启用定时简报前至少添加一个群或私聊目标。
          </p>
        </div>

        <div class="block">
          <div class="block-head">
            <div>
              <h3>包含来源</h3>
              <p class="hint">简报只汇总勾选的订阅类型；AI 摘要不可用时退回原文列表。</p>
            </div>
          </div>
          <div class="kind-grid" data-test="briefings-kinds">
            <label
              v-for="entry in KIND_META"
              :key="entry.kind"
              class="kind-option"
            >
              <input
                v-model="form.include_kinds"
                type="checkbox"
                :value="entry.kind"
                data-test="briefings-kind"
              />
              <span class="kind-icon" aria-hidden="true">{{ entry.icon }}</span>
              <span>{{ entry.label }}</span>
            </label>
          </div>
        </div>

        <p v-if="saveError" class="notice error" role="alert" data-test="briefings-save-error">
          {{ saveError }}
        </p>
        <p v-if="saveMessage" class="notice" role="status" data-test="briefings-save-message">
          {{ saveMessage }}
        </p>
        <div class="form-actions">
          <AppButton
            type="submit"
            variant="primary"
            :disabled="saving"
            data-test="briefings-save"
          >
            {{ saving ? '保存中…' : '保存设置' }}
          </AppButton>
        </div>
      </form>
    </SectionCard>

    <SectionCard
      title="简报预览"
      :description="preview
        ? `下一期：${periodLabel(preview.period)}（${preview.period_key}），只读预览。`
        : '只读预览，不会发送，也不会改变定时状态。'"
      icon="◉"
    >
      <template #actions>
        <AppButton
          size="sm"
          :disabled="previewLoading"
          data-test="briefings-preview-refresh"
          @click="loadPreview"
        >
          {{ previewLoading ? '生成中…' : '刷新预览' }}
        </AppButton>
      </template>

      <p v-if="previewLoading" class="notice" data-test="briefings-preview-loading">
        正在生成简报预览…
      </p>
      <p v-else-if="previewError" class="notice error" role="alert" data-test="briefings-preview-error">
        {{ previewError }}
      </p>
      <div v-else-if="preview" class="preview" data-test="briefings-preview">
        <div class="preview-head">
          <strong data-test="briefings-preview-title">{{ preview.title }}</strong>
          <span class="pill">{{ preview.period_key }}</span>
          <span v-if="preview.baseline" class="pill">首期基线</span>
          <span v-if="preview.fallback" class="pill warn">AI 降级</span>
          <span v-if="preview.quiet" class="pill warn">静默时段</span>
        </div>

        <p v-if="preview.warning" class="notice" data-test="briefings-preview-warning">
          {{ preview.warning }}
        </p>
        <p v-if="preview.quiet" class="notice" data-test="briefings-preview-quiet">
          当前处于静默时段：定时发送会记录为跳过，不会在静默结束后补发。
        </p>

        <ul v-if="preview.bullets.length" class="bullet-list" data-test="briefings-bullets">
          <li v-for="(bullet, index) in preview.bullets" :key="index" data-test="briefings-bullet">
            {{ bullet }}
          </li>
        </ul>
        <p class="preview-paragraph" data-test="briefings-paragraph">{{ preview.paragraph }}</p>

        <div v-if="preview.sources.length" class="sources" data-test="briefings-sources">
          <h3>来源</h3>
          <ul class="list-reset">
            <li v-for="source in preview.sources" :key="source.id" data-test="briefings-source">
              <a
                v-if="source.source_url"
                :href="source.source_url"
                target="_blank"
                rel="noopener noreferrer"
              >{{ source.title || source.id }}</a>
              <span v-else>{{ source.title || source.id }}</span>
              <small>{{ kindLabel(source.kind) }}</small>
            </li>
          </ul>
          <p v-if="preview.items_truncated" class="hint">来源过多，仅展示前一部分。</p>
        </div>

        <p v-if="preview.errors.length" class="notice error" role="alert" data-test="briefings-source-errors">
          部分来源不可用：{{ preview.errors.map((error) => `${kindLabel(error.kind)}（${error.reason}）`).join('；') }}
        </p>

        <dl class="preview-meta">
          <div>
            <dt>生成时间</dt>
            <dd data-test="briefings-generated-at">{{ formatTime(preview.generated_at) }}</dd>
          </div>
          <div>
            <dt>模型</dt>
            <dd data-test="briefings-model">
              {{ preview.model || (preview.fallback ? 'AI 降级（原文列表）' : '未使用模型') }}
            </dd>
          </div>
          <div>
            <dt>新增条目</dt>
            <dd data-test="briefings-new-count">{{ preview.new_ids.length }}</dd>
          </div>
          <div>
            <dt>发送目标</dt>
            <dd data-test="briefings-target-count">{{ preview.targets.length }}</dd>
          </div>
          <div>
            <dt>下一期</dt>
            <dd data-test="briefings-next-due">{{ formatTime(preview.next_due_at) }}</dd>
          </div>
        </dl>

        <p v-if="sendError" class="notice error" role="alert" data-test="briefings-send-error">
          {{ sendError }}
        </p>
        <div class="form-actions">
          <AppButton
            variant="primary"
            :disabled="sending || preview.targets.length === 0"
            data-test="briefings-send-once"
            @click="sendOnce"
          >
            {{ sending ? '排队中…' : '立即发送一次' }}
          </AppButton>
          <span class="hint">机器人进程会在下一轮检查时发送；不改变定时状态。</span>
        </div>
      </div>
    </SectionCard>

    <SectionCard
      title="最近发送"
      description="按简报类型记录最近一次的周期、状态与时间；失败的周期不会循环重试。"
      icon="◷"
    >
      <ul class="last-list list-reset" data-test="briefings-last-sends">
        <li
          v-for="period in PERIODS"
          :key="period"
          class="last-row"
          data-test="briefings-last-send"
        >
          <strong>{{ periodLabel(period) }}</strong>
          <span class="pill" :class="{ warn: lastSends[period]?.last_status === 'failed' }">
            {{ statusLabel(lastSends[period]?.last_status ?? null) }}
          </span>
          <span class="mono">{{ lastSends[period]?.last_key ?? '尚未发送' }}</span>
          <span class="time">{{ formatTime(lastSends[period]?.last_at ?? null) }}</span>
          <small v-if="lastSends[period]?.last_error" class="error-text">
            {{ lastSends[period]?.last_error }}
          </small>
        </li>
      </ul>
    </SectionCard>
  </section>
</template>

<style scoped>
.briefings-page {
  display: grid;
  gap: var(--space-4, 16px);
}
.briefing-form {
  display: grid;
  gap: 18px;
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px;
}
.switch-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.block {
  display: grid;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--line-soft);
}
.block-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.block-head h3 {
  margin: 0 0 4px;
  font-size: 15px;
}
.target-list {
  display: grid;
  gap: 8px;
}
.target-row {
  display: grid;
  grid-template-columns: minmax(120px, 160px) minmax(160px, 1fr) auto;
  gap: 8px;
  align-items: center;
}
.kind-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.kind-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
  cursor: pointer;
}
.kind-option input {
  margin: 0;
}
.kind-icon {
  color: var(--accent, var(--ink-subtle));
}
.form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.preview {
  display: grid;
  gap: 12px;
}
.preview-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.bullet-list {
  margin: 0;
  padding-left: 20px;
  display: grid;
  gap: 6px;
}
.preview-paragraph {
  margin: 0;
  line-height: 1.7;
  color: var(--ink);
}
.sources h3 {
  margin: 0 0 6px;
  font-size: 14px;
}
.sources ul {
  display: grid;
  gap: 4px;
}
.sources li {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: baseline;
}
.sources small {
  color: var(--ink-subtle);
}
.preview-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
  margin: 0;
}
.preview-meta div {
  display: grid;
  gap: 2px;
}
.preview-meta dt {
  color: var(--ink-subtle);
  font-size: 12px;
}
.preview-meta dd {
  margin: 0;
}
.last-list {
  display: grid;
  gap: 8px;
}
.last-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line-soft);
}
.last-row:last-child {
  border-bottom: 0;
}
.last-row .mono {
  font-family: var(--font-mono, monospace);
}
.last-row .time {
  color: var(--ink-subtle);
}
.last-row .error-text {
  flex-basis: 100%;
}
.pill.warn {
  border-color: var(--warn, #b7791f);
  color: var(--warn, #b7791f);
}
@media (max-width: 720px) {
  .target-row {
    grid-template-columns: 1fr;
  }
}
</style>
