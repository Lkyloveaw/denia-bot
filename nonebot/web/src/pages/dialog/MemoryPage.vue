<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import Combobox from '../../components/ui/Combobox.vue'
import Drawer from '../../components/ui/Drawer.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type Memory = {
  id: number
  text: string
  source: string
  created_at: string
  kind: string
  scope_id: string
  confidence: number
  observation_count: number
}

type UserResponse = {
  memories?: unknown
  enabled?: unknown
  stats?: unknown
}

type Settings = {
  enabled: boolean
  group_limit: number
  private_limit: number
}

const KIND_OPTIONS: ListboxOption[] = [
  { value: 'fact', label: '事实', description: '稳定偏好、身份与长期信息' },
  { value: 'impression', label: '印象', description: '模型对用户的短期判断' },
]
const KIND_LABELS: Record<string, string> = { fact: '事实', impression: '印象' }
const SOURCE_LABELS: Record<string, string> = { private: '私聊', group: '群聊' }
const LIMIT_MIN = 1
const LIMIT_MAX = 200

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const settings = ref<Settings>({ enabled: true, group_limit: 5, private_limit: 30 })
const settingsLoading = ref(true)
const settingsBusy = ref(false)
const settingsError = ref('')

const knownUsers = ref<string[]>([])
const userChoice = ref('')
const userQuery = ref('')
const loading = ref(false)
const loadError = ref('')
const loadedUser = ref('')
const memories = ref<Memory[]>([])
const enabled = ref(true)
const stats = ref<Record<string, number>>({})
const sourceFilter = ref('all')
const kindFilter = ref('all')

const drawerOpen = ref(false)
const drawerBusy = ref(false)
const drawerError = ref('')
const editId = ref<number | null>(null)
const editText = ref('')
const editKind = ref('fact')
const editScope = ref('')
const editConfidence = ref<string | number>('0.8')
const original = ref<Memory | null>(null)

const filtered = computed(() =>
  memories.value.filter(
    (memory) =>
      (sourceFilter.value === 'all' || memory.source === sourceFilter.value) &&
      (kindFilter.value === 'all' || memory.kind === kindFilter.value),
  ),
)
const knownUserOptions = computed<ListboxOption[]>(() =>
  knownUsers.value.map((user) => ({ value: user, label: user })),
)
const loaded = computed(() => loadedUser.value !== '')
const limitsValid = computed(
  () =>
    Number.isInteger(settings.value.group_limit) &&
    settings.value.group_limit >= LIMIT_MIN &&
    settings.value.group_limit <= LIMIT_MAX &&
    Number.isInteger(settings.value.private_limit) &&
    settings.value.private_limit >= LIMIT_MIN &&
    settings.value.private_limit <= LIMIT_MAX,
)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value.trim() : fallback
}

function number(value: unknown, fallback = 0): number {
  const parsed = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function parseMemory(value: unknown): Memory | null {
  if (!isRecord(value)) return null
  const id = number(value.id, 0)
  const memoryText = text(value.text)
  if (!id || !memoryText) return null
  return {
    id,
    text: memoryText,
    source: text(value.source, 'private'),
    created_at: text(value.created_at),
    kind: text(value.kind, 'fact') || 'fact',
    scope_id: text(value.scope_id),
    confidence: Math.min(1, Math.max(0, number(value.confidence, 0.8))),
    observation_count: number(value.observation_count, 0),
  }
}

function parseSettings(value: unknown): Settings {
  if (!isRecord(value)) return { enabled: true, group_limit: 5, private_limit: 30 }
  return {
    enabled: value.enabled !== false,
    group_limit: number(value.group_limit, 5),
    private_limit: number(value.private_limit, 30),
  }
}

async function loadSettings(): Promise<void> {
  settingsLoading.value = true
  settingsError.value = ''
  try {
    const data = await api.get<{ settings?: unknown }>('/api/memory/settings')
    settings.value = parseSettings(data.settings)
  } catch (exc) {
    settingsError.value = errorText(exc, '记忆设置加载失败')
  } finally {
    settingsLoading.value = false
  }
}

async function saveSettings(): Promise<void> {
  if (!limitsValid.value) {
    settingsError.value = `群/私聊上限须为 ${LIMIT_MIN} 到 ${LIMIT_MAX} 的整数`
    return
  }
  settingsBusy.value = true
  settingsError.value = ''
  try {
    const data = await api.post<{ settings?: unknown }>('/api/memory/settings', {
      settings: settings.value,
    })
    settings.value = parseSettings(data.settings)
    toast.push('记忆设置已保存', 'success')
  } catch (exc) {
    settingsError.value = errorText(exc, '记忆设置保存失败')
  } finally {
    settingsBusy.value = false
  }
}

async function loadUsers(): Promise<void> {
  try {
    const data = await api.get<{ users?: unknown }>('/api/state')
    knownUsers.value = Array.isArray(data.users)
      ? data.users.filter((user): user is string => typeof user === 'string')
      : []
  } catch {
    knownUsers.value = []
  }
}

function onUserChoice(value: string): void {
  if (knownUsers.value.includes(value)) {
    userChoice.value = value
    userQuery.value = ''
  } else {
    userQuery.value = value
  }
}

function onUserSearch(value: string): void {
  userQuery.value = value.trim()
  if (!userQuery.value) userChoice.value = ''
}

async function loadUser(id = (userQuery.value || userChoice.value).trim()): Promise<void> {
  if (!/^\d+$/.test(id)) {
    loadError.value = '请输入纯数字 QQ 号'
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const data = await api.get<UserResponse>(`/api/user/${encodeURIComponent(id)}`)
    const list = Array.isArray(data.memories)
      ? data.memories.map(parseMemory).filter((item): item is Memory => item !== null)
      : []
    memories.value = list
    enabled.value = data.enabled !== false
    stats.value = isRecord(data.stats)
      ? Object.fromEntries(
          Object.entries(data.stats)
            .map(([key, value]) => [key, number(value, 0)] as const)
            .filter(([, value]) => value > 0),
        )
      : {}
    loadedUser.value = id
    if (knownUsers.value.includes(id)) {
      userChoice.value = id
      userQuery.value = ''
    }
  } catch (exc) {
    loadError.value = errorText(exc, '用户记忆加载失败')
    loadedUser.value = ''
    memories.value = []
  } finally {
    loading.value = false
  }
}

async function toggleUserMemory(value: boolean): Promise<void> {
  if (!loaded.value) return
  const previous = enabled.value
  enabled.value = value
  try {
    await api.post('/api/memory', {
      user: loadedUser.value,
      action: value ? '开启' : '关闭',
    })
    toast.push(value ? '已开启该用户记忆' : '已关闭该用户记忆', 'success')
  } catch (exc) {
    enabled.value = previous
    toast.push(errorText(exc, '切换失败'), 'error')
  }
}

function openEdit(memory: Memory): void {
  original.value = memory
  editId.value = memory.id
  editText.value = memory.text
  editKind.value = memory.kind === 'impression' ? 'impression' : 'fact'
  editScope.value = memory.scope_id
  editConfidence.value = String(memory.confidence)
  drawerError.value = ''
  drawerOpen.value = true
}

async function saveEdit(): Promise<void> {
  if (!original.value || !loaded.value) return
  const confidenceText = String(editConfidence.value).trim()
  if (confidenceText === '') {
    drawerError.value = '置信度不能为空'
    return
  }
  const confidence = Number(confidenceText)
  if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
    drawerError.value = '置信度须在 0 到 1 之间'
    return
  }
  const scope = editScope.value.trim()
  if (scope !== '' && scope !== 'private' && !/^\d+$/.test(scope)) {
    drawerError.value = '范围须为空、private 或纯数字群号'
    return
  }
  if (editText.value.trim().length < 4 || editText.value.trim().length > 120) {
    drawerError.value = '记忆文本须在 4 到 120 个字符之间'
    return
  }
  drawerBusy.value = true
  drawerError.value = ''
  try {
    await api.post('/api/memory/update', {
      user: loadedUser.value,
      id: original.value.id,
      text: editText.value.trim(),
      kind: editKind.value,
      scope_id: scope,
      confidence,
    })
    drawerOpen.value = false
    toast.push('记忆已保存', 'success')
    try {
      await loadUser(loadedUser.value)
    } catch (exc) {
      loadError.value = errorText(exc, '保存成功，但记忆刷新失败')
    }
  } catch (exc) {
    drawerError.value = errorText(exc, '记忆保存失败')
  } finally {
    drawerBusy.value = false
  }
}

async function removeMemory(memory: Memory): Promise<void> {
  const ok = await ask({
    title: '删除记忆',
    message: `删除「${memory.text}」？此操作不可撤销。`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    await api.post('/api/memory', {
      user: loadedUser.value,
      action: '忘记',
      id: String(memory.id),
    })
  } catch (exc) {
    toast.push(errorText(exc, '删除失败'), 'error')
    return
  }
  toast.push('记忆已删除', 'success')
  try {
    await loadUser(loadedUser.value)
  } catch (exc) {
    loadError.value = errorText(exc, '删除成功，但记忆刷新失败')
  }
}

function scopeLabel(memory: Memory): string {
  if (memory.scope_id === 'private') return '私聊'
  if (memory.scope_id) return `群 ${memory.scope_id}`
  return memory.source === 'group' ? '群（未记录）' : '未限定'
}

onMounted(async () => {
  await Promise.all([loadSettings(), loadUsers()])
})
</script>

<template>
  <section class="memory-page" data-test="memory-page">
    <SectionCard
      title="记忆设置"
      description="群聊与私聊分别限制保留条数；保存后下一次提取生效。"
      icon="◈"
    >
      <form class="settings" @submit.prevent="saveSettings">
        <AppSwitch v-model="settings.enabled" label="启用自动记忆" />
        <AppField id="memory-group-limit" label="群聊上限" :hint="`${LIMIT_MIN}–${LIMIT_MAX} 条/用户`">
          <input
            id="memory-group-limit"
            v-model.number="settings.group_limit"
            type="number"
            :min="LIMIT_MIN"
            :max="LIMIT_MAX"
            step="1"
          />
        </AppField>
        <AppField id="memory-private-limit" label="私聊上限" :hint="`${LIMIT_MIN}–${LIMIT_MAX} 条/用户`">
          <input
            id="memory-private-limit"
            v-model.number="settings.private_limit"
            type="number"
            :min="LIMIT_MIN"
            :max="LIMIT_MAX"
            step="1"
          />
        </AppField>
        <div class="settings-actions">
          <AppButton
            type="submit"
            variant="primary"
            :disabled="settingsBusy || settingsLoading || !limitsValid"
          >
            {{ settingsBusy ? '保存中…' : '保存设置' }}
          </AppButton>
        </div>
      </form>
      <p v-if="settingsError" class="error" role="alert">{{ settingsError }}</p>
    </SectionCard>

    <SectionCard title="用户记忆" description="查看、纠正文本并调整类型、范围与置信度。" icon="◇">
      <form class="lookup" @submit.prevent="loadUser()">
        <AppField id="memory-user" label="QQ 号" hint="可从已知用户中选一个，或直接输入。">
          <Combobox
            :model-value="userChoice"
            :options="knownUserOptions"
            label="QQ 号"
            placeholder="例如 10001"
            allow-custom
            @update:model-value="onUserChoice"
            @search="onUserSearch"
          />
        </AppField>
        <AppButton type="submit" variant="primary" :disabled="loading">
          {{ loading ? '加载中…' : '加载记忆' }}
        </AppButton>
      </form>
      <div v-if="knownUsers.length" class="known">
        <button
          v-for="user in knownUsers.slice(0, 12)"
          :key="user"
          type="button"
          class="chip"
          :class="{ active: user === loadedUser }"
          @click="loadUser(user)"
        >
          {{ user }}
        </button>
      </div>
      <p v-if="loadError" class="error" role="alert">{{ loadError }}</p>

      <template v-if="loaded">
        <div class="user-head">
          <div>
            <h3>{{ loadedUser }}</h3>
            <p class="hint">
              {{ stats.memories ?? memories.length }} 条记忆 ·
              {{ stats.relations ?? 0 }} 条关系 ·
              {{ stats.conflicts ?? 0 }} 条冲突
            </p>
          </div>
          <AppSwitch
            :model-value="enabled"
            label="该用户启用记忆"
            @update:model-value="toggleUserMemory"
          />
        </div>

        <div class="filters">
          <div class="segmented" role="group" aria-label="来源筛选">
            <button
              v-for="option in [
                { value: 'all', label: '全部' },
                { value: 'private', label: '私聊' },
                { value: 'group', label: '群聊' },
              ]"
              :key="option.value"
              type="button"
              :class="{ active: sourceFilter === option.value }"
              :aria-pressed="sourceFilter === option.value"
              @click="sourceFilter = option.value"
            >
              {{ option.label }}
            </button>
          </div>
          <div class="segmented" role="group" aria-label="类型筛选">
            <button
              v-for="option in [
                { value: 'all', label: '全部类型' },
                { value: 'fact', label: '事实' },
                { value: 'impression', label: '印象' },
              ]"
              :key="option.value"
              type="button"
              :class="{ active: kindFilter === option.value }"
              :aria-pressed="kindFilter === option.value"
              @click="kindFilter = option.value"
            >
              {{ option.label }}
            </button>
          </div>
        </div>

        <p v-if="!filtered.length" class="hint empty">
          {{ memories.length ? '当前筛选没有记忆。' : '该用户还没有记忆。' }}
        </p>
        <ul v-else class="memories" data-test="memory-list">
          <li v-for="memory in filtered" :key="memory.id" class="memory">
            <div class="memory-main">
              <p class="memory-text">{{ memory.text }}</p>
              <div class="badges">
                <span class="badge">{{ SOURCE_LABELS[memory.source] ?? memory.source }}</span>
                <span class="badge">{{ KIND_LABELS[memory.kind] ?? memory.kind }}</span>
                <span class="badge">{{ scopeLabel(memory) }}</span>
                <span class="badge">置信度 {{ memory.confidence.toFixed(2) }}</span>
                <span v-if="memory.observation_count" class="badge">
                  观察 {{ memory.observation_count }}
                </span>
              </div>
            </div>
            <div class="memory-actions">
              <AppButton size="sm" @click="openEdit(memory)">编辑</AppButton>
              <AppButton size="sm" variant="danger" @click="removeMemory(memory)">删除</AppButton>
            </div>
          </li>
        </ul>
      </template>
    </SectionCard>

    <Drawer :open="drawerOpen" title="编辑记忆" @close="drawerOpen = false">
      <form class="drawer-form" @submit.prevent="saveEdit">
        <AppField id="memory-edit-text" label="记忆文本" hint="4–120 个字符，保存后重新生成向量关系。">
          <textarea id="memory-edit-text" v-model="editText" rows="4" maxlength="120" />
        </AppField>
        <div class="field">
          <span>类型</span>
          <Listbox v-model="editKind" :options="KIND_OPTIONS" label="记忆类型" />
        </div>
        <AppField id="memory-edit-scope" label="范围" hint="private 或群号；留空表示未限定。">
          <input id="memory-edit-scope" v-model="editScope" maxlength="30" />
        </AppField>
        <AppField id="memory-edit-confidence" label="置信度" hint="0–1">
          <input
            id="memory-edit-confidence"
            v-model="editConfidence"
            type="number"
            min="0"
            max="1"
            step="0.05"
          />
        </AppField>
        <p v-if="drawerError" class="error" role="alert">{{ drawerError }}</p>
        <div class="drawer-actions">
          <AppButton @click="drawerOpen = false">取消</AppButton>
          <AppButton type="submit" variant="primary" :disabled="drawerBusy">
            {{ drawerBusy ? '保存中…' : '保存' }}
          </AppButton>
        </div>
      </form>
    </Drawer>
  </section>
</template>

<style scoped>
.memory-page {
  display: grid;
  gap: 16px;
}
.settings {
  display: grid;
  grid-template-columns: auto minmax(150px, 1fr) minmax(150px, 1fr) auto;
  gap: 14px;
  align-items: end;
  margin-top: 12px;
}
.settings-actions {
  align-self: end;
}
.lookup {
  display: grid;
  grid-template-columns: minmax(180px, 1fr) auto;
  gap: 10px;
  align-items: end;
  margin-top: 12px;
}
.known {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.chip {
  padding: 3px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}
.chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--text);
}
.user-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.user-head h3 {
  margin: 0 0 4px;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
}
.segmented {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--line);
  border-radius: 8px;
}
.segmented button {
  padding: 5px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.segmented button.active {
  background: var(--accent-soft);
  color: var(--text);
}
.memories {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.memory {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.memory-main {
  min-width: 0;
  flex: 1 1 320px;
}
.memory-text {
  margin: 0 0 7px;
  line-height: 1.55;
}
.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.badge {
  padding: 1px 7px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--muted);
  font-size: 12px;
}
.memory-actions {
  display: flex;
  gap: 6px;
  align-items: start;
}
.drawer-form {
  display: grid;
  gap: 14px;
}
.field {
  display: grid;
  gap: 6px;
  font-size: 13px;
}
.drawer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.empty {
  padding: 28px 8px;
  text-align: center;
}
.error {
  color: var(--bad);
  margin-top: 8px;
}
textarea {
  min-height: 96px;
  resize: vertical;
}
@media (max-width: 900px) {
  .settings {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 600px) {
  .lookup {
    grid-template-columns: 1fr;
  }
  .memory-actions {
    width: 100%;
    justify-content: flex-end;
  }
}
</style>
