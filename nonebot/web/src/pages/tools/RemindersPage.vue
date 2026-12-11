<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import Dialog from '../../components/ui/Dialog.vue'
import EmptyState from '../../components/ui/EmptyState.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type Reminder = {
  id: number
  owner_id: string
  scope: string
  text: string
  due_at: number
  due_at_iso: string
  timezone: string
  quiet_start: string | null
  quiet_end: string | null
  repeat: string
  status: string
  created_at: number
  updated_at: number
  last_error: string
  attempts: number
}

type ListResponse = {
  reminders?: unknown
  count?: unknown
}

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const SCOPE_OPTIONS: ListboxOption[] = [
  { value: 'private', label: '私聊' },
  { value: 'group', label: '群聊' },
]
const REPEAT_OPTIONS: ListboxOption[] = [
  { value: 'none', label: '不重复' },
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
]
const STATUS_FILTER_OPTIONS: ListboxOption[] = [
  { value: '', label: '全部状态' },
  { value: 'pending', label: '待发送' },
  { value: 'done', label: '已发送' },
  { value: 'cancelled', label: '已取消' },
  { value: 'failed', label: '发送失败' },
]
const STATUS_LABELS: Record<string, string> = {
  pending: '待发送',
  done: '已发送',
  cancelled: '已取消',
  failed: '发送失败',
}
const REPEAT_LABELS: Record<string, string> = {
  none: '不重复',
  daily: '每天',
  weekly: '每周',
}

const reminders = ref<Reminder[]>([])
const loading = ref(true)
const loaded = ref(false)
const loadError = ref('')
const busyId = ref(0)

const ownerFilter = ref('')
const scopeFilter = ref('')
const statusFilter = ref('')

const ownerId = ref('')
const scopeKind = ref('private')
const targetId = ref('')
const text = ref('')
const dueLocal = ref(defaultDue())
const timezone = ref('Asia/Shanghai')
const repeat = ref('none')
const quietStart = ref('')
const quietEnd = ref('')
const submitting = ref(false)
const formError = ref('')

const editing = ref<Reminder | null>(null)
const editText = ref('')
const editDue = ref('')
const editTimezone = ref('Asia/Shanghai')
const editRepeat = ref('none')
const editQuietStart = ref('')
const editQuietEnd = ref('')
const editSaving = ref(false)
const editError = ref('')

const targetLabel = computed(() => (scopeKind.value === 'group' ? '群号' : 'QQ 号'))
const canSubmit = computed(
  () =>
    !submitting.value &&
    ownerId.value.trim() !== '' &&
    targetId.value.trim() !== '' &&
    text.value.trim() !== '' &&
    dueLocal.value !== '',
)
const editOpen = computed(() => editing.value !== null)

function defaultDue(): string {
  return formatInZone(Math.floor(Date.now() / 1000) + 3600, 'Asia/Shanghai')
}

function zoneParts(epochSeconds: number, zone: string): Record<string, string> {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: zone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
  const parts: Record<string, string> = {}
  for (const part of formatter.formatToParts(new Date(epochSeconds * 1000))) {
    if (part.type !== 'literal') parts[part.type] = part.value
  }
  if (parts.hour === '24') parts.hour = '00'
  return parts
}

function formatInZone(epochSeconds: number, zone: string): string {
  try {
    const parts = zoneParts(epochSeconds, zone)
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`
  } catch {
    const date = new Date(epochSeconds * 1000)
    const pad = (value: number) => String(value).padStart(2, '0')
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
  }
}

function formatLocal(epochSeconds: number, zone: string): string {
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: zone,
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(new Date(epochSeconds * 1000))
  } catch {
    return '时间未知'
  }
}

function scopeLabel(scope: string): string {
  if (scope.startsWith('group:')) return `群 ${scope.slice(6)}`
  if (scope.startsWith('private:')) return `私聊 ${scope.slice(8)}`
  return scope
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status
}

function repeatLabel(value: string): string {
  return REPEAT_LABELS[value] ?? value
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function cleanReminder(value: unknown): Reminder | null {
  if (!isRecord(value)) return null
  const id = value.id
  const due = value.due_at
  if (typeof id !== 'number' || typeof due !== 'number') return null
  return {
    id,
    owner_id: typeof value.owner_id === 'string' ? value.owner_id : String(value.owner_id ?? ''),
    scope: typeof value.scope === 'string' ? value.scope : '',
    text: typeof value.text === 'string' ? value.text : '',
    due_at: due,
    due_at_iso: typeof value.due_at_iso === 'string' ? value.due_at_iso : '',
    timezone: typeof value.timezone === 'string' ? value.timezone : 'Asia/Shanghai',
    quiet_start: typeof value.quiet_start === 'string' ? value.quiet_start : null,
    quiet_end: typeof value.quiet_end === 'string' ? value.quiet_end : null,
    repeat: typeof value.repeat === 'string' ? value.repeat : 'none',
    status: typeof value.status === 'string' ? value.status : 'pending',
    created_at: typeof value.created_at === 'number' ? value.created_at : 0,
    updated_at: typeof value.updated_at === 'number' ? value.updated_at : 0,
    last_error: typeof value.last_error === 'string' ? value.last_error : '',
    attempts: typeof value.attempts === 'number' ? value.attempts : 0,
  }
}

async function loadReminders(): Promise<void> {
  loading.value = true
  loadError.value = ''
  const params = new URLSearchParams()
  if (ownerFilter.value.trim()) params.set('owner', ownerFilter.value.trim())
  if (scopeFilter.value.trim()) params.set('scope', scopeFilter.value.trim())
  if (statusFilter.value) params.set('status', statusFilter.value)
  const query = params.toString()
  try {
    const data = await api.get<ListResponse>(`/api/reminders${query ? `?${query}` : ''}`)
    const items = Array.isArray(data.reminders) ? data.reminders : []
    reminders.value = items
      .map(cleanReminder)
      .filter((item): item is Reminder => item !== null)
    loaded.value = true
  } catch (exc) {
    loadError.value = errorText(exc, '提醒列表加载失败')
  } finally {
    loading.value = false
  }
}

function validateForm(): string {
  if (!ownerId.value.trim()) return '请填写提醒对象 QQ 号'
  if (!/^[1-9][0-9]{0,19}$/.test(ownerId.value.trim())) return '提醒对象 QQ 号格式无效'
  if (!targetId.value.trim()) return `请填写${targetLabel.value}`
  if (!/^[1-9][0-9]{0,19}$/.test(targetId.value.trim())) return `${targetLabel.value}格式无效`
  if (!text.value.trim()) return '请填写提醒内容'
  if ([...text.value.trim()].length > 500) return '提醒内容最多 500 字'
  if (!dueLocal.value) return '请选择提醒时间'
  if (quietStart.value && !quietEnd.value) return '请同时填写安静结束时间'
  if (!quietStart.value && quietEnd.value) return '请同时填写安静开始时间'
  return ''
}

async function submitCreate(): Promise<void> {
  formError.value = validateForm()
  if (formError.value) return
  submitting.value = true
  try {
    await api.post('/api/reminders', {
      owner_id: ownerId.value.trim(),
      scope: `${scopeKind.value}:${targetId.value.trim()}`,
      text: text.value.trim(),
      due_at: dueLocal.value,
      timezone: timezone.value.trim(),
      quiet_start: quietStart.value || null,
      quiet_end: quietEnd.value || null,
      repeat: repeat.value,
    })
    toast.push('提醒已创建', 'success')
    text.value = ''
    dueLocal.value = defaultDue()
    quietStart.value = ''
    quietEnd.value = ''
    await loadReminders()
  } catch (exc) {
    formError.value = errorText(exc, '创建提醒失败')
  } finally {
    submitting.value = false
  }
}

function openEdit(row: Reminder): void {
  editing.value = row
  editText.value = row.text
  editTimezone.value = row.timezone
  editDue.value = formatInZone(row.due_at, row.timezone)
  editRepeat.value = row.repeat
  editQuietStart.value = row.quiet_start ?? ''
  editQuietEnd.value = row.quiet_end ?? ''
  editError.value = ''
}

function closeEdit(): void {
  if (editSaving.value) return
  editing.value = null
  editError.value = ''
}

function validateEdit(): string {
  if (!editText.value.trim()) return '请填写提醒内容'
  if ([...editText.value.trim()].length > 500) return '提醒内容最多 500 字'
  if (!editDue.value) return '请选择提醒时间'
  if (editQuietStart.value && !editQuietEnd.value) return '请同时填写安静结束时间'
  if (!editQuietStart.value && editQuietEnd.value) return '请同时填写安静开始时间'
  return ''
}

async function saveEdit(): Promise<void> {
  const row = editing.value
  if (!row) return
  editError.value = validateEdit()
  if (editError.value) return
  editSaving.value = true
  try {
    await api.post(`/api/reminders/${row.id}`, {
      text: editText.value.trim(),
      due_at: editDue.value,
      timezone: editTimezone.value.trim(),
      quiet_start: editQuietStart.value || null,
      quiet_end: editQuietEnd.value || null,
      repeat: editRepeat.value,
    })
    editing.value = null
    toast.push('提醒已保存', 'success')
    await loadReminders()
  } catch (exc) {
    editError.value = errorText(exc, '保存提醒失败')
  } finally {
    editSaving.value = false
  }
}

async function cancelReminder(row: Reminder): Promise<void> {
  const confirmed = await ask({
    title: '取消提醒',
    message: `确定取消提醒 #${row.id}「${row.text}」吗？`,
    confirmText: '取消提醒',
    cancelText: '保留',
    danger: true,
  })
  if (!confirmed) return
  busyId.value = row.id
  try {
    await api.post(`/api/reminders/${row.id}/cancel`, {})
    toast.push(`提醒 #${row.id} 已取消`, 'success')
    await loadReminders()
  } catch (exc) {
    toast.push(errorText(exc, '取消提醒失败'), 'error')
  } finally {
    busyId.value = 0
  }
}

function resetFilters(): void {
  ownerFilter.value = ''
  scopeFilter.value = ''
  statusFilter.value = ''
  void loadReminders()
}

onMounted(loadReminders)
</script>

<template>
  <div class="reminders-page" data-test="reminders-page">
    <SectionCard
      title="创建提醒"
      description="按指定时区保存；安静时段内不发送，自动顺延到结束时刻。"
      icon="⏰"
      data-test="reminder-create"
    >
      <form class="reminder-form" novalidate @submit.prevent="submitCreate">
        <div class="reminder-grid">
          <AppField
            id="reminder-owner"
            label="提醒对象 QQ"
            hint="接收提醒并可管理此条提醒的账号。"
          >
            <input
              id="reminder-owner"
              v-model="ownerId"
              type="text"
              inputmode="numeric"
              autocomplete="off"
              placeholder="例如：10001"
              data-test="reminder-owner"
            />
          </AppField>
          <AppField id="reminder-scope-field" label="发送到">
            <Listbox
              v-model="scopeKind"
              :options="SCOPE_OPTIONS"
              label="发送范围"
              data-test="reminder-scope"
            />
          </AppField>
          <AppField id="reminder-target" :label="targetLabel">
            <input
              id="reminder-target"
              v-model="targetId"
              type="text"
              inputmode="numeric"
              autocomplete="off"
              :placeholder="scopeKind === 'group' ? '群号' : 'QQ 号'"
              data-test="reminder-target"
            />
          </AppField>
          <AppField
            id="reminder-text"
            label="提醒内容"
            hint="最多 500 字；会作为纯文本发送，不解析 CQ 码。"
          >
            <textarea
              id="reminder-text"
              v-model="text"
              rows="2"
              maxlength="500"
              placeholder="例如：喝水、开会、交作业"
              data-test="reminder-text"
            />
          </AppField>
          <AppField id="reminder-due" label="提醒时间" hint="按右侧时区解释。">
            <input
              id="reminder-due"
              v-model="dueLocal"
              type="datetime-local"
              data-test="reminder-due"
            />
          </AppField>
          <AppField id="reminder-timezone" label="时区" hint="IANA 名称，例如 Asia/Shanghai、UTC。">
            <input
              id="reminder-timezone"
              v-model="timezone"
              type="text"
              autocomplete="off"
              placeholder="Asia/Shanghai"
              data-test="reminder-timezone"
            />
          </AppField>
          <AppField id="reminder-repeat" label="重复">
            <Listbox
              v-model="repeat"
              :options="REPEAT_OPTIONS"
              label="重复方式"
              data-test="reminder-repeat"
            />
          </AppField>
          <AppField id="reminder-quiet-start" label="安静开始" hint="HH:MM；与结束相同表示不启用。">
            <input
              id="reminder-quiet-start"
              v-model="quietStart"
              type="time"
              data-test="reminder-quiet-start"
            />
          </AppField>
          <AppField id="reminder-quiet-end" label="安静结束" hint="HH:MM，与开始成对填写。">
            <input
              id="reminder-quiet-end"
              v-model="quietEnd"
              type="time"
              data-test="reminder-quiet-end"
            />
          </AppField>
        </div>
        <div v-if="formError" class="notice error" role="alert" data-test="reminder-error">
          {{ formError }}
        </div>
        <div class="form-actions">
          <AppButton
            type="submit"
            variant="primary"
            :disabled="!canSubmit"
            data-test="reminder-submit"
          >
            {{ submitting ? '创建中…' : '创建提醒' }}
          </AppButton>
          <span class="text-hint">创建后机器人会在到期时发送到所选会话。</span>
        </div>
      </form>
    </SectionCard>

    <SectionCard
      title="提醒列表"
      description="管理员可管理全部提醒；编辑与取消只作用于尚未结束的条目。"
      icon="≡"
      data-test="reminder-list-card"
    >
      <template #actions>
        <AppButton size="sm" :disabled="loading" data-test="reminder-refresh" @click="loadReminders">
          {{ loading ? '刷新中…' : '刷新' }}
        </AppButton>
      </template>

      <div class="reminder-filters">
        <AppField id="reminder-filter-owner" label="按对象筛选">
          <input
            id="reminder-filter-owner"
            v-model="ownerFilter"
            type="text"
            inputmode="numeric"
            placeholder="QQ 号"
            data-test="reminder-filter-owner"
          />
        </AppField>
        <AppField id="reminder-filter-scope" label="按会话筛选">
          <input
            id="reminder-filter-scope"
            v-model="scopeFilter"
            type="text"
            placeholder="private:10001 或 group:20001"
            data-test="reminder-filter-scope"
          />
        </AppField>
        <AppField id="reminder-filter-status" label="按状态筛选">
          <Listbox
            v-model="statusFilter"
            :options="STATUS_FILTER_OPTIONS"
            label="提醒状态"
            data-test="reminder-filter-status"
          />
        </AppField>
        <div class="filter-actions">
          <AppButton size="sm" data-test="reminder-filter-apply" @click="loadReminders">
            应用筛选
          </AppButton>
          <AppButton size="sm" variant="ghost" data-test="reminder-filter-reset" @click="resetFilters">
            清空
          </AppButton>
        </div>
      </div>

      <div v-if="loadError" class="notice error" role="alert" data-test="reminder-list-error">
        <span>提醒列表加载失败：{{ loadError }}</span>
        <AppButton size="sm" data-test="reminder-list-retry" @click="loadReminders">重试</AppButton>
      </div>

      <div v-if="!loaded && loading" class="notice" data-test="reminder-loading">
        正在读取提醒…
      </div>

      <ul v-else-if="reminders.length" class="reminder-list list-reset" data-test="reminder-list">
        <li
          v-for="row in reminders"
          :key="row.id"
          class="reminder-row"
          data-test="reminder-row"
          :data-reminder-id="String(row.id)"
        >
          <div class="reminder-main">
            <div class="reminder-title">
              <span class="reminder-id">#{{ row.id }}</span>
              <span class="pill reminder-status" :data-status="row.status" data-test="reminder-status">
                {{ statusLabel(row.status) }}
              </span>
              <span class="reminder-scope" data-test="reminder-scope-value">{{ scopeLabel(row.scope) }}</span>
              <span class="reminder-owner">对象 {{ row.owner_id }}</span>
            </div>
            <p class="reminder-text" data-test="reminder-text-value">{{ row.text }}</p>
            <p class="reminder-meta">
              <time data-test="reminder-due-time">{{ formatLocal(row.due_at, row.timezone) }}</time>
              <span>{{ row.timezone }}</span>
              <span v-if="row.repeat !== 'none'">{{ repeatLabel(row.repeat) }}</span>
              <span v-if="row.quiet_start && row.quiet_end">
                安静 {{ row.quiet_start }}–{{ row.quiet_end }}
              </span>
              <span v-if="row.attempts > 0">尝试 {{ row.attempts }} 次</span>
            </p>
            <p v-if="row.last_error" class="reminder-error" data-test="reminder-last-error">
              最近失败：{{ row.last_error }}
            </p>
          </div>
          <div class="reminder-actions">
            <AppButton
              size="sm"
              :disabled="row.status !== 'pending' || editSaving"
              data-test="reminder-edit"
              @click="openEdit(row)"
            >
              编辑
            </AppButton>
            <AppButton
              size="sm"
              variant="danger"
              :disabled="row.status !== 'pending' || busyId === row.id"
              data-test="reminder-cancel"
              @click="cancelReminder(row)"
            >
              {{ busyId === row.id ? '取消中…' : '取消' }}
            </AppButton>
          </div>
        </li>
      </ul>

      <EmptyState
        v-else-if="loaded && !loadError"
        title="还没有提醒"
        description="在上方创建第一条提醒。"
        data-test="reminder-empty"
      />
    </SectionCard>

    <Dialog
      :open="editOpen"
      title="编辑提醒"
      description="仅待发送的提醒可编辑；修改时区后，下方时间按新时区解释。"
      width="560px"
      data-test="reminder-edit-dialog"
      @close="closeEdit"
    >
      <form id="reminder-edit-form" class="reminder-edit-form" novalidate @submit.prevent="saveEdit">
        <AppField id="reminder-edit-text" label="提醒内容">
          <textarea
            id="reminder-edit-text"
            v-model="editText"
            rows="2"
            maxlength="500"
            data-test="reminder-edit-text"
          />
        </AppField>
        <AppField id="reminder-edit-due" label="提醒时间">
          <input
            id="reminder-edit-due"
            v-model="editDue"
            type="datetime-local"
            data-test="reminder-edit-due"
          />
        </AppField>
        <AppField id="reminder-edit-timezone" label="时区" hint="IANA 名称，例如 Asia/Shanghai、UTC。">
          <input
            id="reminder-edit-timezone"
            v-model="editTimezone"
            type="text"
            autocomplete="off"
            placeholder="Asia/Shanghai"
            data-test="reminder-edit-timezone"
          />
        </AppField>
        <AppField id="reminder-edit-repeat" label="重复">
          <Listbox
            v-model="editRepeat"
            :options="REPEAT_OPTIONS"
            label="重复方式"
            data-test="reminder-edit-repeat"
          />
        </AppField>
        <div class="reminder-edit-grid">
          <AppField id="reminder-edit-quiet-start" label="安静开始">
            <input
              id="reminder-edit-quiet-start"
              v-model="editQuietStart"
              type="time"
              data-test="reminder-edit-quiet-start"
            />
          </AppField>
          <AppField id="reminder-edit-quiet-end" label="安静结束">
            <input
              id="reminder-edit-quiet-end"
              v-model="editQuietEnd"
              type="time"
              data-test="reminder-edit-quiet-end"
            />
          </AppField>
        </div>
        <div v-if="editError" class="notice error" role="alert" data-test="reminder-edit-error">
          {{ editError }}
        </div>
      </form>
      <template #actions>
        <AppButton size="sm" :disabled="editSaving" data-test="reminder-edit-cancel" @click="closeEdit">
          放弃
        </AppButton>
        <AppButton
          size="sm"
          variant="primary"
          type="submit"
          form="reminder-edit-form"
          :disabled="editSaving"
          data-test="reminder-edit-save"
        >
          {{ editSaving ? '保存中…' : '保存' }}
        </AppButton>
      </template>
    </Dialog>
  </div>
</template>

<style scoped>
.reminders-page {
  display: grid;
  gap: 20px;
}

.reminder-form {
  display: grid;
  gap: 14px;
}

.reminder-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px 16px;
}

.reminder-grid :deep(textarea) {
  min-height: 64px;
}

.reminder-filters {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px 16px;
  align-items: end;
  margin-bottom: 16px;
}

.filter-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.reminder-list {
  display: grid;
  gap: 10px;
}

.reminder-row {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-3);
}

.reminder-main {
  min-width: 0;
  display: grid;
  gap: 6px;
}

.reminder-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--text-8);
  font-size: var(--fs-12);
}

.reminder-id {
  font-variant-numeric: tabular-nums;
  color: var(--text-8);
}

.reminder-status[data-status='pending'] {
  color: var(--ok, #3a9d5d);
}

.reminder-status[data-status='failed'] {
  color: var(--danger, #c0392b);
}

.reminder-text {
  margin: 0;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.reminder-meta {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin: 0;
  color: var(--text-8);
  font-size: var(--fs-12);
}

.reminder-error {
  margin: 0;
  color: var(--danger, #c0392b);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.reminder-actions {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  flex-shrink: 0;
}

.reminder-edit-form {
  display: grid;
  gap: 12px;
}

.reminder-edit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

@media (max-width: 640px) {
  .reminder-row {
    flex-direction: column;
  }

  .reminder-actions {
    align-self: flex-end;
  }
}
</style>
