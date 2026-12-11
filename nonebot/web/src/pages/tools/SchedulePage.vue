<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useSessionStore } from '../../stores/session'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import Dropzone from '../../components/ui/Dropzone.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type ScheduleEvent = {
  id: string
  scope: string
  owner: string
  title: string
  start: string
  end: string
  start_ts: number
  end_ts: number
  start_label: string
  end_label: string
  location: string
  source: string
  source_id: string
  remind_minutes: number
  created_at: string
  updated_at: string
  reminded: boolean
}

type ScheduleDay = {
  weekday: number
  label: string
  date: string
  events: ScheduleEvent[]
}

type Conflict = {
  event_ids: string[]
  weekday: number
  date: string
  start: string
  end: string
  minutes: number
}

type WeekView = {
  timezone: string
  week_start: string
  week_end: string
  days: ScheduleDay[]
  conflicts: Conflict[]
  event_count: number
}

type FormatInfo = {
  format: string
  label: string
  available: boolean
  reason: string | null
}

type ImportResult = {
  imported: number
  updated: number
  skipped: number
  warnings: string[]
  format: string
}

const MAX_UPLOAD = 5 * 1024 * 1024
const ACCEPT = '.ics,.xlsx,.pdf'
const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

const REMINDER_OPTIONS: ListboxOption[] = [
  { value: '0', label: '不提醒' },
  { value: '5', label: '提前 5 分钟' },
  { value: '10', label: '提前 10 分钟' },
  { value: '15', label: '提前 15 分钟' },
  { value: '30', label: '提前 30 分钟' },
  { value: '60', label: '提前 1 小时' },
  { value: '120', label: '提前 2 小时' },
  { value: '1440', label: '提前 1 天' },
]

const api = useApi()
const session = useSessionStore()
const toast = useToast()
const { ask } = useConfirm()

const loading = ref(true)
const loadError = ref('')
const events = ref<ScheduleEvent[]>([])
const formats = ref<FormatInfo[]>([])
const timezone = ref('Asia/Shanghai')
const maxEvents = ref(2000)
const week = ref<WeekView | null>(null)
const anchor = ref('')

const importing = ref(false)
const importMessage = ref('')
const importWarnings = ref<string[]>([])

const saving = ref(false)
const deleting = ref('')
const editingId = ref('')
const formError = ref('')
const form = reactive({
  title: '',
  start: '',
  end: '',
  location: '',
  remind: '0',
})

const weekQuery = computed(() =>
  anchor.value ? `/api/schedule/week?anchor=${encodeURIComponent(anchor.value)}` : '/api/schedule/week',
)
const conflictIds = computed(() => {
  const ids = new Set<string>()
  for (const conflict of week.value?.conflicts ?? []) {
    for (const id of conflict.event_ids) ids.add(id)
  }
  return ids
})
const eventTitles = computed(() => {
  const titles = new Map<string, string>()
  for (const day of week.value?.days ?? []) {
    for (const item of day.events) titles.set(item.id, item.title)
  }
  return titles
})
const unavailableFormats = computed(() => formats.value.filter((item) => !item.available))
const visibleEvents = computed(() => events.value.slice(0, 100))
const canSave = computed(
  () =>
    !saving.value &&
    form.title.trim() !== '' &&
    form.start !== '' &&
    form.end !== '',
)
const reminderLabel = (value: number): string =>
  value > 0 ? `提前 ${value} 分钟提醒` : '不提醒'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function num(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function bool(value: unknown): boolean {
  return value === true
}

function parseEvent(value: unknown): ScheduleEvent | null {
  if (!isRecord(value)) return null
  const id = text(value.id)
  if (!id) return null
  return {
    id,
    scope: text(value.scope, 'panel'),
    owner: text(value.owner, 'admin'),
    title: text(value.title, '未命名日程'),
    start: text(value.start),
    end: text(value.end),
    start_ts: num(value.start_ts),
    end_ts: num(value.end_ts),
    start_label: text(value.start_label, text(value.start).slice(11, 16)),
    end_label: text(value.end_label, text(value.end).slice(11, 16)),
    location: text(value.location),
    source: text(value.source, 'manual'),
    source_id: text(value.source_id),
    remind_minutes: num(value.remind_minutes),
    created_at: text(value.created_at),
    updated_at: text(value.updated_at),
    reminded: bool(value.reminded),
  }
}

function parseEventList(value: unknown): ScheduleEvent[] {
  if (!Array.isArray(value)) return []
  return value.map(parseEvent).filter((item): item is ScheduleEvent => item !== null)
}

function parseFormat(value: unknown): FormatInfo | null {
  if (!isRecord(value)) return null
  const format = text(value.format)
  if (!format) return null
  return {
    format,
    label: text(value.label, format),
    available: value.available !== false,
    reason: typeof value.reason === 'string' ? value.reason : null,
  }
}

function parseFormats(value: unknown): FormatInfo[] {
  if (!Array.isArray(value)) return []
  return value.map(parseFormat).filter((item): item is FormatInfo => item !== null)
}

function parseWeek(value: unknown): WeekView | null {
  if (!isRecord(value)) return null
  const days = Array.isArray(value.days)
    ? value.days
        .filter(isRecord)
        .map((day) => ({
          weekday: num(day.weekday),
          label: text(day.label, WEEKDAYS[num(day.weekday)] ?? ''),
          date: text(day.date),
          events: parseEventList(day.events),
        }))
    : []
  const conflicts = Array.isArray(value.conflicts)
    ? value.conflicts
        .filter(isRecord)
        .map((conflict) => ({
          event_ids: Array.isArray(conflict.event_ids)
            ? conflict.event_ids.filter((item): item is string => typeof item === 'string')
            : [],
          weekday: num(conflict.weekday),
          date: text(conflict.date),
          start: text(conflict.start),
          end: text(conflict.end),
          minutes: num(conflict.minutes),
        }))
    : []
  return {
    timezone: text(value.timezone, 'Asia/Shanghai'),
    week_start: text(value.week_start),
    week_end: text(value.week_end),
    days,
    conflicts,
    event_count: num(value.event_count),
  }
}

function errorText(exc: unknown, fallback: string): string {
  if (exc instanceof ApiError) return exc.message || fallback
  if (exc instanceof Error && exc.message) return exc.message
  return fallback
}

async function responseJson(response: Response): Promise<unknown> {
  const raw = await response.text()
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

function responseDetail(data: unknown): string {
  return isRecord(data) ? text(data.detail) : ''
}

function isoDate(value: Date): string {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function displayWhen(item: ScheduleEvent): string {
  const day = item.start.slice(0, 10)
  return `${day} ${item.start_label}-${item.end_label}`
}

function sourceLabel(source: string): string {
  if (source === 'ics') return 'ICS 导入'
  if (source === 'xlsx') return 'Excel 导入'
  if (source === 'pdf') return 'PDF 导入'
  return '手动录入'
}

function weekdayLabel(index: number): string {
  return WEEKDAYS[index] ?? ''
}

function conflictText(conflict: Conflict): string {
  const names = conflict.event_ids
    .map((id) => eventTitles.value.get(id) ?? '未知日程')
    .join(' / ')
  const stamp = conflict.start.slice(5, 16).replace('T', ' ')
  return `${weekdayLabel(conflict.weekday)} ${stamp} · ${names}（重叠 ${conflict.minutes} 分钟）`
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const [listData, weekData] = await Promise.all([
      api.get<unknown>('/api/schedule'),
      api.get<unknown>(weekQuery.value),
    ])
    if (isRecord(listData)) {
      events.value = parseEventList(listData.events)
      formats.value = parseFormats(listData.formats)
      timezone.value = text(listData.timezone, 'Asia/Shanghai')
      maxEvents.value = num(listData.max_events, 2000)
    }
    week.value = parseWeek(weekData)
  } catch (exc) {
    loadError.value = errorText(exc, '加载课表失败')
  } finally {
    loading.value = false
  }
}

function shiftWeek(delta: number): void {
  const baseDate = week.value?.week_start || isoDate(new Date())
  const parsed = new Date(`${baseDate}T00:00:00`)
  if (Number.isNaN(parsed.getTime())) return
  parsed.setDate(parsed.getDate() + delta * 7)
  anchor.value = isoDate(parsed)
  void load()
}

function currentWeek(): void {
  anchor.value = ''
  void load()
}

async function importFiles(picked: File[]): Promise<void> {
  if (!picked.length || importing.value) return
  const file = picked[0]
  if (!/\.(ics|xlsx|pdf)$/i.test(file.name)) {
    toast.push('仅支持 .ics、.xlsx 或 .pdf 课表文件', 'error')
    return
  }
  if (file.size > MAX_UPLOAD) {
    toast.push(`文件不能超过 ${Math.round(MAX_UPLOAD / 1024 / 1024)} MB`, 'error')
    return
  }
  importing.value = true
  importMessage.value = `正在导入 ${file.name}…`
  importWarnings.value = []
  const body = new FormData()
  body.append('file', file)
  try {
    const response = await fetch('/api/schedule/import', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': session.csrf },
      body,
    })
    const data = await responseJson(response)
    if (!response.ok) {
      if (response.status === 401) throw new Error('登录已过期，请重新登录')
      throw new Error(responseDetail(data) || `导入失败（${response.status}）`)
    }
    const result: ImportResult = {
      imported: isRecord(data) ? num(data.imported) : 0,
      updated: isRecord(data) ? num(data.updated) : 0,
      skipped: isRecord(data) ? num(data.skipped) : 0,
      warnings: isRecord(data) && Array.isArray(data.warnings)
        ? data.warnings.filter((item): item is string => typeof item === 'string')
        : [],
      format: isRecord(data) ? text(data.format) : '',
    }
    importWarnings.value = result.warnings
    importMessage.value =
      `已导入 ${result.imported} 条，更新 ${result.updated} 条` +
      (result.skipped ? `，跳过 ${result.skipped} 条` : '') +
      '。'
    toast.push(`课表导入完成：新增 ${result.imported}，更新 ${result.updated}`, 'success')
    await load()
  } catch (exc) {
    importMessage.value = errorText(exc, '导入课表失败')
    toast.push(importMessage.value, 'error')
  } finally {
    importing.value = false
  }
}

function onReject(message: string): void {
  toast.push(message, 'error')
}

function resetForm(): void {
  editingId.value = ''
  formError.value = ''
  form.title = ''
  form.start = ''
  form.end = ''
  form.location = ''
  form.remind = '0'
}

function editEvent(item: ScheduleEvent): void {
  editingId.value = item.id
  formError.value = ''
  form.title = item.title
  form.start = item.start.slice(0, 16)
  form.end = item.end.slice(0, 16)
  form.location = item.location
  form.remind = String(item.remind_minutes)
}

async function saveEvent(): Promise<void> {
  formError.value = ''
  if (!form.title.trim()) {
    formError.value = '请填写标题'
    return
  }
  if (!form.start || !form.end) {
    formError.value = '请填写开始与结束时间'
    return
  }
  if (form.end <= form.start) {
    formError.value = '结束时间必须晚于开始时间'
    return
  }
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      title: form.title.trim(),
      start: form.start,
      end: form.end,
      location: form.location.trim(),
      remind_minutes: Number(form.remind) || 0,
    }
    if (editingId.value) payload.id = editingId.value
    await api.post('/api/schedule', payload)
    toast.push(editingId.value ? '日程已更新' : '日程已创建', 'success')
    resetForm()
    await load()
  } catch (exc) {
    formError.value = errorText(exc, '保存日程失败')
  } finally {
    saving.value = false
  }
}

async function removeEvent(item: ScheduleEvent): Promise<void> {
  if (deleting.value) return
  const confirmed = await ask({
    title: '删除日程',
    message: `确定删除「${item.title}」？删除后不会自动恢复。`,
    confirmText: '删除',
    danger: true,
  })
  if (!confirmed) return
  deleting.value = item.id
  try {
    await api.post(`/api/schedule/${encodeURIComponent(item.id)}/delete`)
    if (editingId.value === item.id) resetForm()
    toast.push('日程已删除', 'success')
    await load()
  } catch (exc) {
    toast.push(errorText(exc, '删除日程失败'), 'error')
  } finally {
    deleting.value = ''
  }
}

onMounted(async () => {
  await load()
})
</script>

<template>
  <section class="schedule-page" data-test="schedule-page">
    <p v-if="loadError" class="notice error" role="alert" data-test="schedule-error">
      {{ loadError }}
      <AppButton size="sm" :disabled="loading" @click="load">重试</AppButton>
    </p>

    <div v-if="unavailableFormats.length" class="notice" role="status" data-test="schedule-formats">
      <strong>部分导入格式不可用：</strong>
      <span v-for="item in unavailableFormats" :key="item.format" class="format-warning">
        {{ item.label }}：{{ item.reason || '依赖未安装' }}
      </span>
    </div>

    <SectionCard
      title="本周课表"
      :description="`按周一到周日查看；时间按 ${timezone} 显示，重叠日程只标记、不自动删除。`"
      icon="▦"
    >
      <template #actions>
        <div class="week-actions">
          <AppButton size="sm" :disabled="loading" @click="shiftWeek(-1)">上一周</AppButton>
          <AppButton size="sm" :disabled="loading" @click="currentWeek">本周</AppButton>
          <AppButton size="sm" :disabled="loading" @click="shiftWeek(1)">下一周</AppButton>
          <AppButton size="sm" :disabled="loading" @click="load">刷新</AppButton>
        </div>
      </template>

      <p v-if="loading" class="hint">加载中…</p>
      <template v-else-if="week">
        <p class="hint" data-test="schedule-range">
          {{ week.week_start }} 至 {{ week.week_end }} · 共 {{ week.event_count }} 个日程
        </p>

        <div class="week-grid" data-test="schedule-week">
          <article
            v-for="day in week.days"
            :key="day.weekday"
            class="day-column"
            :data-test="`schedule-day-${day.weekday}`"
          >
            <header class="day-head">
              <strong>{{ day.label }}</strong>
              <small>{{ day.date.slice(5) }}</small>
            </header>
            <p v-if="!day.events.length" class="day-empty">无日程</p>
            <ul v-else class="day-events">
              <li
                v-for="item in day.events"
                :key="item.id"
                class="event-card"
                :class="{ conflict: conflictIds.has(item.id) }"
                :data-test="`schedule-event-${item.id}`"
              >
                <div class="event-time">
                  {{ item.start_label }}-{{ item.end_label }}
                  <span
                    v-if="conflictIds.has(item.id)"
                    class="conflict-badge"
                    data-test="schedule-conflict-badge"
                  >冲突</span>
                </div>
                <strong class="event-title">{{ item.title }}</strong>
                <small v-if="item.location" class="event-meta">@ {{ item.location }}</small>
                <small v-if="item.remind_minutes" class="event-meta">
                  {{ reminderLabel(item.remind_minutes) }}
                </small>
                <div class="event-actions">
                  <AppButton size="sm" variant="ghost" @click="editEvent(item)">编辑</AppButton>
                  <AppButton
                    size="sm"
                    variant="ghost"
                    :disabled="deleting === item.id"
                    @click="removeEvent(item)"
                  >删除</AppButton>
                </div>
              </li>
            </ul>
          </article>
        </div>

        <div class="conflicts" data-test="schedule-conflicts">
          <strong>时间冲突：</strong>
          <p v-if="!week.conflicts.length" class="hint">本周没有时间冲突。</p>
          <ul v-else>
            <li v-for="(conflict, index) in week.conflicts" :key="index">
              {{ conflictText(conflict) }}
            </li>
          </ul>
        </div>
      </template>
    </SectionCard>

    <SectionCard
      title="导入课表"
      description="读取 .ics、.xlsx 或 .pdf 文件；仅在本机解析，不联网。PDF 仅支持文本型、每行「日期 开始 结束 标题[ | 地点]」；扫描件不支持。"
      icon="↥"
    >
      <div data-test="schedule-import">
        <Dropzone
          :accept="ACCEPT"
          :max-size="MAX_UPLOAD"
          :label="importing ? '正在导入…' : '拖入或点击选择 .ics / .xlsx / .pdf 课表文件'"
          @files="importFiles"
          @reject="onReject"
        />
      </div>
      <p class="hint">
        ICS 支持 DTSTART/DTEND/SUMMARY/LOCATION，自动展开折行；Excel 使用首个工作表，
        表头须包含「日期 / 开始 / 结束 / 标题」，可选「地点 / 提醒」。
        公式、宏和外部链接会被拒绝；PDF 仅支持文本型、每行
        「日期 开始 结束 标题[ | 地点]」，扫描件不支持；单次最多 500 条，
        单文件不超过 {{ Math.round(MAX_UPLOAD / 1024 / 1024) }} MB。
      </p>
      <p v-if="importing || importMessage" class="hint" role="status" aria-live="polite" data-test="schedule-import-status">
        {{ importMessage }}
      </p>
      <ul v-if="importWarnings.length" class="warnings" data-test="schedule-warnings">
        <li v-for="(warning, index) in importWarnings" :key="index">{{ warning }}</li>
      </ul>
    </SectionCard>

    <SectionCard
      title="手动录入"
      description="手动创建或编辑日程；时间按服务器时区解释。提醒只发送一次，不会重复。"
      icon="✎"
    >
      <form class="schedule-form" data-test="schedule-form" @submit.prevent="saveEvent">
        <p v-if="editingId" class="hint editing" data-test="schedule-editing">
          正在编辑：{{ form.title || '未命名日程' }}
          <AppButton size="sm" @click="resetForm">取消编辑</AppButton>
        </p>

        <AppField id="schedule-title" label="标题" hint="最多 120 个字符。">
          <input
            id="schedule-title"
            v-model="form.title"
            type="text"
            maxlength="120"
            required
            data-test="schedule-title"
          />
        </AppField>

        <div class="grid-2">
          <AppField id="schedule-start" label="开始时间" :hint="`按 ${timezone} 解释本地时间`">
            <input
              id="schedule-start"
              v-model="form.start"
              type="datetime-local"
              required
              data-test="schedule-start"
            />
          </AppField>
          <AppField id="schedule-end" label="结束时间">
            <input
              id="schedule-end"
              v-model="form.end"
              type="datetime-local"
              required
              data-test="schedule-end"
            />
          </AppField>
        </div>

        <div class="grid-2">
          <AppField id="schedule-location" label="地点" hint="可选，最多 120 个字符。">
            <input
              id="schedule-location"
              v-model="form.location"
              type="text"
              maxlength="120"
              data-test="schedule-location"
            />
          </AppField>
          <AppField id="schedule-remind" label="提醒" hint="在设定时间前通过私聊提醒管理员。">
            <Listbox
              id="schedule-remind"
              v-model="form.remind"
              :options="REMINDER_OPTIONS"
              label="提醒时间"
              data-test="schedule-remind"
            />
          </AppField>
        </div>

        <p v-if="formError" class="notice error" role="alert" data-test="schedule-form-error">
          {{ formError }}
        </p>

        <div class="form-actions">
          <AppButton type="submit" variant="primary" :disabled="!canSave" data-test="schedule-submit">
            {{ saving ? '保存中…' : editingId ? '保存修改' : '创建日程' }}
          </AppButton>
          <span class="hint">日程总数上限 {{ maxEvents }} 条。</span>
        </div>
      </form>
    </SectionCard>

    <SectionCard
      title="全部日程"
      description="最多展示最近 100 条；删除前需要确认。"
      icon="≡"
    >
      <p v-if="loading" class="hint">加载中…</p>
      <p v-else-if="!events.length" class="hint" data-test="schedule-empty">
        还没有日程。可以导入 .ics/.xlsx/.pdf 或手动创建。
      </p>
      <ul v-else class="event-list" data-test="schedule-list">
        <li v-for="item in visibleEvents" :key="item.id" class="event-row" data-test="schedule-row">
          <div class="event-main">
            <strong>{{ item.title }}</strong>
            <p class="hint">
              {{ displayWhen(item) }}
              <template v-if="item.location"> · @ {{ item.location }}</template>
              · {{ sourceLabel(item.source) }}
              <template v-if="item.remind_minutes"> · {{ reminderLabel(item.remind_minutes) }}</template>
              <span v-if="conflictIds.has(item.id)" class="conflict-badge">冲突</span>
            </p>
          </div>
          <div class="event-actions">
            <AppButton size="sm" @click="editEvent(item)" data-test="schedule-edit">编辑</AppButton>
            <AppButton
              size="sm"
              variant="danger"
              :disabled="deleting === item.id"
              data-test="schedule-delete"
              @click="removeEvent(item)"
            >删除</AppButton>
          </div>
        </li>
      </ul>
      <p v-if="events.length > visibleEvents.length" class="hint">
        另有 {{ events.length - visibleEvents.length }} 条日程未显示。
      </p>
    </SectionCard>
  </section>
</template>

<style scoped>
.schedule-page {
  display: grid;
  gap: var(--gap-grid);
}
.hint {
  color: var(--text-8);
  font-size: var(--fs-12);
  margin: 8px 0 0;
}
.format-warning {
  display: block;
  margin-top: 4px;
}
.week-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.week-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}
.day-column {
  display: flex;
  flex-direction: column;
  min-height: 150px;
  padding: 8px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.day-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line-soft);
}
.day-head small {
  color: var(--text-8);
  font-size: var(--fs-11);
}
.day-empty {
  margin: 10px 0 0;
  color: var(--text-8);
  font-size: var(--fs-12);
}
.day-events {
  display: grid;
  gap: 6px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.event-card {
  display: grid;
  gap: 3px;
  padding: 7px 8px;
  border: 1px solid var(--line-soft);
  border-left: 3px solid var(--accent);
  border-radius: var(--r-8);
  background: var(--paper);
}
.event-card.conflict {
  border-left-color: var(--danger);
  background: color-mix(in srgb, var(--danger) 7%, var(--paper));
}
.event-time {
  color: var(--text-8);
  font-size: var(--fs-11);
}
.event-title {
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}
.event-meta {
  color: var(--text-8);
  font-size: var(--fs-11);
  overflow-wrap: anywhere;
}
.event-actions {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.conflict-badge {
  display: inline-block;
  margin-left: 4px;
  padding: 1px 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--danger) 15%, transparent);
  color: var(--danger);
  font-size: var(--fs-11);
  font-weight: 600;
}
.conflicts {
  margin-top: 14px;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.conflicts ul {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: var(--fs-13);
}
.conflicts li + li {
  margin-top: 4px;
}
.schedule-form {
  display: grid;
  gap: 14px;
}
.editing {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 0;
}
.warnings {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--danger);
  font-size: var(--fs-12);
}
.event-list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.event-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.event-main {
  min-width: 0;
}
.event-main strong {
  display: block;
  overflow-wrap: anywhere;
}
@media (max-width: 1180px) {
  .week-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 700px) {
  .week-grid {
    grid-template-columns: 1fr;
  }
  .event-row {
    align-items: flex-start;
    flex-direction: column;
  }
  .event-actions {
    justify-content: flex-start;
  }
}
</style>
