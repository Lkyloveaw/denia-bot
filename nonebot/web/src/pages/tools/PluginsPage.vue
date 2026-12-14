<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type FieldType = 'bool' | 'int' | 'float' | 'str'

type FieldSpec = {
  type: FieldType
  default: unknown
  current?: unknown
  label: string
  description: string
  reload?: string
  min?: number
  max?: number
  step?: number
  options?: Array<string | number | boolean>
  required?: boolean
  sensitive?: boolean
  configured?: boolean
}

type PluginEntry = {
  id: string
  label: string
  description: string
  editable: boolean
  fields?: Record<string, FieldSpec>
  panel?: string
  reason?: string
}

type Catalog = {
  available: boolean
  reason: string | null
  version: string | null
  plugins: PluginEntry[]
}

type BatchResult = {
  version: string
  changed: Record<string, string[]>
  restart_required: boolean
  backup?: string | null
}

type PluginToggle = {
  id: string
  module: string
  label: string
  description: string
  core: boolean
  guide: boolean
  enabled: boolean
}

type PluginSwitchView = {
  onboarded: boolean
  disabled: string[]
  plugins: PluginToggle[]
  path?: string
}

type PluginService = {
  service?: string
  managed?: boolean
  backend?: string
  running?: boolean
  warning?: string
}

type PluginSwitchResult = PluginSwitchView & {
  changed?: boolean
  restart_required?: boolean
  service?: PluginService | null
  warning?: string
}

/** 布尔字段保存布尔值；其余字段保留输入框的原始文本，提交前严格解析。 */
type DraftValue = boolean | string

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()

const plugins = ref<PluginSwitchView | null>(null)
const pluginDisabled = ref<Set<string>>(new Set())
const pluginOriginalDisabled = ref<string[]>([])
const pluginLoading = ref(true)
const pluginBusy = ref(false)
const pluginLoadError = ref('')
const pluginRestartRequired = ref(false)
const pluginRestartBusy = ref(false)
const pluginNotice = ref('')
const pluginError = ref('')
const pluginWarning = ref('')
const pluginService = ref<PluginService | null>(null)

const catalog = ref<Catalog | null>(null)
const drafts = ref<Record<string, Record<string, DraftValue>>>({})
const initialDraft = ref<Record<string, Record<string, DraftValue>>>({})
const loading = ref(true)
const busy = ref(false)
const loadError = ref('')
const stale = ref(false)
const staleMessage = ref('配置已变化，请刷新后重新保存。')
const restartRequired = ref(false)
const lastChanged = ref<string[]>([])

const NUMERIC = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/
const INTEGER = /^[+-]?\d+$/

const available = computed(() => catalog.value?.available === true)
const editablePlugins = computed(() => catalog.value?.plugins.filter((plugin) => plugin.editable) ?? [])
const readonlyPlugins = computed(
  () => catalog.value?.plugins.filter((plugin) => !plugin.editable) ?? [],
)
const changed = computed(() =>
  editablePlugins.value
    .map((plugin) => ({ plugin: plugin.id, keys: changedFieldKeys(plugin) }))
    .filter((entry) => entry.keys.length > 0),
)
const pendingKeys = computed(() => changed.value.flatMap((entry) => entry.keys))
const changedCount = computed(() => pendingKeys.value.length)
const saveDisabled = computed(
  () => busy.value || stale.value || !available.value || changedCount.value === 0,
)

const pluginGroups = computed(() => {
  const list = plugins.value?.plugins ?? []
  return [
    {
      key: 'core',
      title: '核心插件',
      hint: '核心插件负责基础接线，不能关闭。',
      items: list.filter((plugin) => plugin.core),
    },
    {
      key: 'guide',
      title: '引导推荐插件',
      hint: '首次启动时推荐启用，可按需关闭。',
      items: list.filter((plugin) => !plugin.core && plugin.guide),
    },
    {
      key: 'optional',
      title: '按需插件',
      hint: '不常用时可以关闭，下次启动不再加载。',
      items: list.filter((plugin) => !plugin.core && !plugin.guide),
    },
  ].filter((group) => group.items.length > 0)
})
const pluginDirty = computed(() => {
  const current = [...pluginDisabled.value].sort()
  const original = pluginOriginalDisabled.value
  return current.length !== original.length || current.some((id, index) => id !== original[index])
})
const pluginSaveDisabled = computed(
  () => pluginBusy.value || !plugins.value || (!pluginDirty.value && plugins.value.onboarded),
)
const pluginOnboarding = computed(() => plugins.value !== null && !plugins.value.onboarded)

function fieldsOf(plugin: PluginEntry): Array<{ key: string; spec: FieldSpec }> {
  return Object.entries(plugin.fields ?? {}).map(([key, spec]) => ({ key, spec }))
}

function hasFields(plugin: PluginEntry): boolean {
  return fieldsOf(plugin).length > 0
}

function changedFieldKeys(plugin: PluginEntry): string[] {
  const current = drafts.value[plugin.id] ?? {}
  const initial = initialDraft.value[plugin.id] ?? {}
  return Object.keys(current).filter((key) => current[key] !== initial[key])
}

function fieldId(pluginId: string, key: string): string {
  return `plugin-field-${pluginId}-${key}`
}

function initialValue(spec: FieldSpec): DraftValue {
  if (spec.sensitive) return ''
  const value = spec.current === undefined ? spec.default : spec.current
  if (spec.type === 'bool') return value === true
  if (value === null || value === undefined) return ''
  return String(value)
}

function setDraft(pluginId: string, key: string, value: DraftValue): void {
  const pluginDraft = drafts.value[pluginId]
  if (pluginDraft) pluginDraft[key] = value
}

function onNumberInput(pluginId: string, key: string, event: Event): void {
  setDraft(pluginId, key, (event.target as HTMLInputElement).value)
}

function onTextInput(pluginId: string, key: string, event: Event): void {
  setDraft(pluginId, key, (event.target as HTMLInputElement).value)
}

function stepFor(spec: FieldSpec): number | 'any' {
  if (spec.step !== undefined) return spec.step
  return spec.type === 'float' ? 'any' : 1
}

function optionsFor(spec: FieldSpec): ListboxOption[] {
  return (spec.options ?? []).map((option) => ({
    value: String(option),
    label: String(option),
  }))
}

function hintFor(spec: FieldSpec): string {
  const parts: string[] = []
  if (spec.required) parts.push('必填')
  if (spec.sensitive) {
    parts.push(spec.configured ? '已配置，保存后不再回显' : '敏感参数，保存后不再回显')
  }
  if (spec.description) parts.push(spec.description)
  if (spec.type === 'int' || spec.type === 'float') {
    const range: string[] = []
    if (spec.min !== undefined) range.push(`最小 ${spec.min}`)
    if (spec.max !== undefined) range.push(`最大 ${spec.max}`)
    if (spec.step !== undefined) range.push(`步长 ${spec.step}`)
    if (range.length) parts.push(range.join('，'))
  }
  if (spec.reload === 'restart') parts.push('重启机器人后生效')
  return parts.join('；')
}

function normalizeValue(spec: FieldSpec, raw: DraftValue): boolean | number | string {
  if (spec.type === 'bool') {
    if (typeof raw !== 'boolean') throw new Error(`「${spec.label}」必须是开关值`)
    return raw
  }
  if (typeof raw !== 'string') throw new Error(`「${spec.label}」的输入无效`)
  const text = raw.trim()
  if (!text) throw new Error(`「${spec.label}」不能为空`)
  if (spec.type === 'str') {
    if (spec.options && !spec.options.map(String).includes(raw)) {
      throw new Error(`「${spec.label}」只能是：${spec.options.join('、')}`)
    }
    return raw
  }
  if (spec.type === 'int') {
    if (!INTEGER.test(text)) throw new Error(`「${spec.label}」必须是整数`)
  } else if (!NUMERIC.test(text)) {
    throw new Error(`「${spec.label}」必须是数字`)
  }
  const value = Number(text)
  if (!Number.isFinite(value)) throw new Error(`「${spec.label}」必须是有效数字`)
  if (spec.type === 'int' && !Number.isSafeInteger(value)) {
    throw new Error(`「${spec.label}」超出安全整数范围`)
  }
  if (spec.min !== undefined && value < spec.min) {
    throw new Error(`「${spec.label}」不能小于 ${spec.min}`)
  }
  if (spec.max !== undefined && value > spec.max) {
    throw new Error(`「${spec.label}」不能大于 ${spec.max}`)
  }
  if (spec.options) {
    const allowed = spec.options.map((option) => Number(option))
    if (!allowed.includes(value)) {
      throw new Error(`「${spec.label}」只能是：${spec.options.join('、')}`)
    }
  }
  return value
}

function buildUpdates(): Record<string, Record<string, boolean | number | string>> | null {
  const current = catalog.value
  if (!current) return null
  const updates: Record<string, Record<string, boolean | number | string>> = {}
  for (const entry of changed.value) {
    const fields = current.plugins.find((plugin) => plugin.id === entry.plugin)?.fields ?? {}
    const values: Record<string, boolean | number | string> = {}
    for (const key of entry.keys) {
      const spec = fields[key]
      const raw = drafts.value[entry.plugin]?.[key]
      if (!spec || raw === undefined) {
        toast.push(`未知参数：${key}`, 'error')
        return null
      }
      try {
        values[key] = normalizeValue(spec, raw)
      } catch (exc) {
        toast.push(exc instanceof Error ? exc.message : '参数不合法', 'error')
        return null
      }
    }
    updates[entry.plugin] = values
  }
  return Object.keys(updates).length ? updates : null
}

function commitDrafts(): void {
  for (const plugin of editablePlugins.value) {
    const pluginDraft = drafts.value[plugin.id]
    if (!pluginDraft) continue
    const cleaned: Record<string, DraftValue> = {}
    for (const [key, value] of Object.entries(pluginDraft)) {
      cleaned[key] = plugin.fields?.[key]?.sensitive ? '' : value
    }
    drafts.value[plugin.id] = cleaned
    initialDraft.value[plugin.id] = { ...cleaned }
  }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await api.get<Catalog>('/api/plugins/schema')
    const nextDrafts: Record<string, Record<string, DraftValue>> = {}
    for (const plugin of data.plugins) {
      if (!plugin.editable || !plugin.fields) continue
      const values: Record<string, DraftValue> = {}
      for (const [key, spec] of Object.entries(plugin.fields)) {
        values[key] = initialValue(spec)
      }
      nextDrafts[plugin.id] = values
    }
    catalog.value = data
    drafts.value = nextDrafts
    initialDraft.value = Object.fromEntries(
      Object.entries(nextDrafts).map(([id, values]) => [id, { ...values }]),
    )
    loadError.value = ''
    stale.value = false
    restartRequired.value = false
    lastChanged.value = []
  } catch (exc) {
    catalog.value = null
    loadError.value = exc instanceof Error ? exc.message : '无法读取插件参数'
    toast.push(loadError.value, 'error')
  } finally {
    loading.value = false
  }
}

async function save(): Promise<void> {
  const current = catalog.value
  if (!current || saveDisabled.value) return
  const updates = buildUpdates()
  if (!updates) return
  busy.value = true
  try {
    const data = await api.post<BatchResult>('/api/plugins/batch', {
      version: current.version,
      updates,
    })
    const keys = Object.values(data.changed ?? {}).flat()
    commitDrafts()
    if (data.version) current.version = data.version
    stale.value = false
    restartRequired.value = Boolean(data.restart_required)
    lastChanged.value = keys
    if (keys.length) {
      toast.push(`已保存 ${keys.length} 个参数：${keys.join('、')}`, 'success')
    } else {
      toast.push('参数与当前配置一致，无需写入', 'info')
    }
  } catch (exc) {
    if (exc instanceof ApiError && exc.status === 409) {
      stale.value = true
      staleMessage.value = exc.message || '配置已变化，请刷新后重新保存。'
      toast.push(staleMessage.value, 'error')
    } else {
      toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
    }
  } finally {
    busy.value = false
  }
}

function applyPluginsView(data: PluginSwitchView): void {
  plugins.value = data
  const disabled = [...(data.disabled ?? [])].sort()
  pluginOriginalDisabled.value = disabled
  pluginDisabled.value = new Set(disabled)
}

function pluginEnabled(id: string): boolean {
  return !pluginDisabled.value.has(id)
}

function togglePlugin(plugin: PluginToggle, enabled: boolean): void {
  if (plugin.core) return
  const next = new Set(pluginDisabled.value)
  if (enabled) next.delete(plugin.id)
  else next.add(plugin.id)
  pluginDisabled.value = next
}

function serviceMessage(): string {
  const service = pluginService.value
  if (!service || !service.managed) return ''
  const backend = service.backend ? `（${service.backend}）` : ''
  return `gsuid_core 服务已${service.running ? '启动' : '停止'}${backend}`
}

async function loadPlugins(): Promise<void> {
  pluginLoading.value = true
  try {
    const data = await api.get<PluginSwitchView>('/api/plugins')
    applyPluginsView(data)
    pluginLoadError.value = ''
    pluginRestartRequired.value = false
    pluginNotice.value = ''
    pluginError.value = ''
    pluginWarning.value = ''
    pluginService.value = null
  } catch (exc) {
    pluginLoadError.value = exc instanceof Error ? exc.message : '无法读取插件开关'
    toast.push(pluginLoadError.value, 'error')
  } finally {
    pluginLoading.value = false
  }
}

async function savePluginSwitches(): Promise<PluginSwitchView | null> {
  if (!plugins.value || pluginBusy.value) return null
  pluginBusy.value = true
  pluginNotice.value = ''
  pluginError.value = ''
  pluginWarning.value = ''
  pluginService.value = null
  try {
    const data = await api.post<PluginSwitchResult>('/api/plugins', {
      disabled: [...pluginDisabled.value].sort(),
      onboarded: true,
    })
    applyPluginsView(data)
    pluginRestartRequired.value = Boolean(data.restart_required)
    pluginService.value = data.service ?? null
    pluginWarning.value = data.warning ?? ''
    const parts = [data.restart_required ? '插件开关已保存，需要重启机器人后生效' : '插件开关已保存']
    const service = serviceMessage()
    if (service) parts.push(service)
    if (data.warning) parts.push(data.warning)
    pluginNotice.value = parts.join('；')
    toast.push(pluginNotice.value, data.warning ? 'error' : 'success')
    return data
  } catch (exc) {
    const message = exc instanceof Error ? exc.message : '插件开关保存失败'
    pluginError.value = message
    toast.push(message, 'error')
    return null
  } finally {
    pluginBusy.value = false
  }
}

async function requestPluginRestart(): Promise<void> {
  if (pluginRestartBusy.value) return
  const confirmed = await ask({
    title: '重启机器人',
    message:
      '插件开关会在重启后生效。重启会中断当前对话和后台任务，Bot 会在数秒到数十秒内离线。确认现在重启？',
    confirmText: '确认重启',
    cancelText: '取消',
    danger: true,
  })
  if (!confirmed) return
  pluginRestartBusy.value = true
  try {
    await api.post<{ ok?: boolean }>('/api/bot-restart')
    pluginRestartRequired.value = false
    pluginNotice.value = '重启请求已提交，等待机器人重新上线。'
    toast.push('重启请求已提交，Bot 正在重新启动', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '重启请求失败', 'error')
  } finally {
    pluginRestartBusy.value = false
  }
}

async function finishPluginOnboarding(): Promise<void> {
  const data = await savePluginSwitches()
  if (!data) return
  await requestPluginRestart()
}

async function skipPluginOnboarding(): Promise<void> {
  const data = await savePluginSwitches()
  if (data) {
    pluginNotice.value = `${pluginNotice.value}；已跳过首次引导，之后可以在本页修改。`
  }
}

onMounted(() => {
  void load()
  void loadPlugins()
})
</script>

<template>
  <div class="plugins-page" data-test="plugins-page">
    <SectionCard
      title="插件开关"
      description="关闭的插件不会在机器人下次启动时加载；设置保存在 data/plugins.json。"
      icon="⏻"
      data-test="plugins-switches"
    >
      <p v-if="pluginLoading" class="notice">正在读取插件开关…</p>
      <div
        v-else-if="pluginLoadError"
        class="notice error"
        data-test="plugins-switch-error"
        role="alert"
      >
        <span>{{ pluginLoadError }}</span>
        <button
          type="button"
          class="btn sm"
          data-test="plugins-switch-retry"
          :disabled="pluginLoading"
          @click="loadPlugins"
        >
          重试
        </button>
      </div>
      <template v-else-if="plugins">
        <div
          v-if="pluginOnboarding"
          class="plugin-guide"
          data-test="plugins-onboarding"
          role="status"
        >
          <strong>首次启动引导</strong>
          <p>
            选择要启用的可选插件。现在关闭的插件不会在机器人下次启动时加载，之后可以在本页修改。
            完成后会重启机器人让开关生效，服务会短暂中断。
          </p>
          <div class="form-actions">
            <button
              type="button"
              class="btn primary"
              data-test="plugins-finish-guide"
              :disabled="pluginBusy || pluginRestartBusy"
              @click="finishPluginOnboarding"
            >
              {{ pluginBusy ? '保存中…' : '完成并重启' }}
            </button>
            <button
              type="button"
              class="btn"
              data-test="plugins-skip-guide"
              :disabled="pluginBusy || pluginRestartBusy"
              @click="skipPluginOnboarding"
            >
              稍后设置
            </button>
          </div>
        </div>

        <section
          v-for="group in pluginGroups"
          :key="group.key"
          class="plugin-group"
          :data-test="`plugins-group-${group.key}`"
        >
          <h3>{{ group.title }}</h3>
          <p class="text-hint">{{ group.hint }}</p>
          <ul class="plugin-switch-list list-reset">
            <li
              v-for="plugin in group.items"
              :key="plugin.id"
              class="plugin-switch-row"
              :class="{ 'is-core': plugin.core }"
              :data-test="`plugin-switch-${plugin.id}`"
            >
              <fieldset
                class="plugin-switch-body"
                :disabled="plugin.core || pluginBusy"
                :aria-label="`${plugin.label}开关`"
              >
                <div class="plugin-switch-head">
                  <AppSwitch
                    :model-value="pluginEnabled(plugin.id)"
                    :label="plugin.label"
                    @update:model-value="togglePlugin(plugin, $event)"
                  />
                  <span class="pill">{{ plugin.module }}</span>
                  <span v-if="plugin.core" class="pill">核心</span>
                  <span v-else-if="plugin.guide" class="pill">引导</span>
                </div>
                <p class="plugin-switch-desc">{{ plugin.description }}</p>
              </fieldset>
            </li>
          </ul>
        </section>

        <div v-if="pluginNotice" class="notice" data-test="plugins-switch-notice" role="status">
          {{ pluginNotice }}
        </div>
        <div
          v-if="pluginError"
          class="notice error"
          data-test="plugins-switch-error-message"
          role="alert"
        >
          {{ pluginError }}
        </div>
        <div
          v-if="pluginRestartRequired"
          class="notice plugin-inline"
          data-test="plugins-switch-restart"
          role="status"
        >
          <span>插件开关已保存，需要重启机器人后生效。</span>
          <button
            type="button"
            class="btn sm primary"
            data-test="plugins-restart-now"
            :disabled="pluginRestartBusy"
            @click="requestPluginRestart"
          >
            {{ pluginRestartBusy ? '提交中…' : '重启机器人' }}
          </button>
        </div>
        <div
          v-if="pluginWarning"
          class="notice error"
          data-test="plugins-switch-warning"
          role="alert"
        >
          {{ pluginWarning }}
        </div>

        <p class="text-hint">
          核心插件不可关闭；关闭 gsuid 时会尝试同步停止 gsuid_core 外部服务。
          设置保存在 {{ plugins?.path || 'data/plugins.json' }}。
        </p>
        <div class="form-actions">
          <button
            type="button"
            class="btn primary"
            data-test="plugins-switch-save"
            :disabled="pluginSaveDisabled"
            @click="savePluginSwitches"
          >
            {{ pluginBusy ? '保存中…' : '保存插件设置' }}
          </button>
          <button
            type="button"
            class="btn"
            data-test="plugins-switch-refresh"
            :disabled="pluginBusy"
            @click="loadPlugins"
          >
            刷新
          </button>
          <span v-if="pluginDirty" class="hint">有未保存的开关改动。</span>
        </div>
      </template>
    </SectionCard>

    <SectionCard
      v-if="loading"
      title="插件参数"
      description="读取可编辑插件与面板归属。"
      icon="⚙"
    >
      <p class="notice">正在读取插件参数…</p>
    </SectionCard>

    <SectionCard v-else-if="loadError" title="插件参数" description="读取失败。" icon="⚙">
      <div class="notice error" role="alert">{{ loadError }}</div>
      <div class="form-actions">
        <button type="button" class="btn" data-test="plugins-retry" :disabled="loading" @click="load">
          重试
        </button>
      </div>
    </SectionCard>

    <template v-else>
      <div v-if="!available" class="notice error" data-test="plugins-unavailable" role="alert">
        {{ catalog?.reason || '.env 不存在，无法保存参数' }}
      </div>

      <SectionCard
        v-for="plugin in editablePlugins"
        :key="plugin.id"
        :title="plugin.label"
        :description="plugin.description"
        icon="⚙"
        data-test="plugin-card"
        :data-plugin="plugin.id"
      >
        <fieldset
          class="form-grid plugin-fields"
          :disabled="!available || busy"
          :aria-label="`${plugin.label}参数`"
        >
          <template v-for="field in fieldsOf(plugin)" :key="field.key">
            <div
              v-if="field.spec.type === 'bool'"
              class="plugin-field"
              :data-test="`plugin-field-${plugin.id}-${field.key}`"
            >
              <AppSwitch
                :model-value="drafts[plugin.id][field.key] === true"
                :label="field.spec.label"
                @update:model-value="setDraft(plugin.id, field.key, $event)"
              />
              <small class="plugin-hint">{{ hintFor(field.spec) }}</small>
            </div>

            <div
              v-else-if="field.spec.options && field.spec.options.length"
              class="field"
              :data-test="`plugin-field-${plugin.id}-${field.key}`"
            >
              <span>{{ field.spec.label }}</span>
              <Listbox
                :model-value="String(drafts[plugin.id][field.key] ?? '')"
                :options="optionsFor(field.spec)"
                :label="field.spec.label"
                :disabled="!available || busy"
                @update:model-value="setDraft(plugin.id, field.key, $event)"
              />
              <small>{{ hintFor(field.spec) }}</small>
            </div>

            <AppField
              v-else-if="field.spec.type === 'int' || field.spec.type === 'float'"
              :id="fieldId(plugin.id, field.key)"
              :label="field.spec.label"
              :hint="hintFor(field.spec)"
            >
              <input
                :id="fieldId(plugin.id, field.key)"
                type="number"
                inputmode="decimal"
                :value="String(drafts[plugin.id][field.key] ?? '')"
                :min="field.spec.min"
                :max="field.spec.max"
                :step="stepFor(field.spec)"
                :data-test="`plugin-input-${plugin.id}-${field.key}`"
                @input="onNumberInput(plugin.id, field.key, $event)"
              />
            </AppField>

            <AppField
              v-else-if="field.spec.sensitive"
              :id="fieldId(plugin.id, field.key)"
              :label="field.spec.label"
              :hint="hintFor(field.spec)"
            >
              <input
                :id="fieldId(plugin.id, field.key)"
                type="password"
                autocomplete="new-password"
                placeholder="留空表示不修改"
                :value="String(drafts[plugin.id][field.key] ?? '')"
                :data-test="`plugin-input-${plugin.id}-${field.key}`"
                @input="onTextInput(plugin.id, field.key, $event)"
              />
            </AppField>

            <AppField
              v-else
              :id="fieldId(plugin.id, field.key)"
              :label="field.spec.label"
              :hint="hintFor(field.spec)"
            >
              <input
                :id="fieldId(plugin.id, field.key)"
                type="text"
                :value="String(drafts[plugin.id][field.key] ?? '')"
                :data-test="`plugin-input-${plugin.id}-${field.key}`"
                @input="onTextInput(plugin.id, field.key, $event)"
              />
            </AppField>
          </template>
        </fieldset>

        <p v-if="!hasFields(plugin)" class="text-hint">没有可配置参数。</p>
        <p
          v-if="changedFieldKeys(plugin).length"
          class="plugin-changed"
          :data-test="`plugin-changed-${plugin.id}`"
        >
          待保存：{{ changedFieldKeys(plugin).join('、') }}
        </p>
      </SectionCard>

      <SectionCard
        v-if="readonlyPlugins.length"
        title="面板管理与只读插件"
        description="这些插件的配置由各自面板或子功能管理，不在插件页重复暴露。"
        icon="▤"
        data-test="plugins-readonly"
      >
        <ul class="plugin-readonly list-reset">
          <li
            v-for="plugin in readonlyPlugins"
            :key="plugin.id"
            class="plugin-readonly-item"
            :class="{ disabled: !plugin.panel }"
            :aria-disabled="plugin.panel ? undefined : 'true'"
            :data-test="`plugin-readonly-${plugin.id}`"
          >
            <div class="plugin-readonly-head">
              <strong>{{ plugin.label }}</strong>
              <span v-if="plugin.panel" class="pill">由「{{ plugin.panel }}」面板管理</span>
              <span v-else class="pill">不可配置</span>
            </div>
            <span v-if="plugin.panel" class="plugin-readonly-note">
              配置已在「{{ plugin.panel }}」面板中提供，本页不重复修改。
            </span>
            <span v-else class="plugin-readonly-note">
              {{ plugin.reason || '无可配置参数' }}
            </span>
            <small v-if="plugin.description">{{ plugin.description }}</small>
          </li>
        </ul>
      </SectionCard>

      <SectionCard
        title="保存修改"
        description="所有修改一次提交；任一参数不合法则整批不保存。"
        icon="⇩"
      >
        <div v-if="stale" class="notice error plugin-inline" data-test="plugins-stale" role="alert">
          <span>{{ staleMessage }}</span>
          <button
            type="button"
            class="btn sm"
            data-test="plugins-stale-refresh"
            :disabled="busy"
            @click="load"
          >
            刷新配置
          </button>
        </div>

        <div
          v-if="restartRequired"
          class="notice plugin-inline"
          data-test="plugins-restart"
          role="status"
        >
          参数已写入 .env，需要重启机器人后生效。
        </div>

        <p v-if="pendingKeys.length" class="plugin-changed" data-test="plugins-pending">
          待保存 {{ pendingKeys.length }} 个参数：{{ pendingKeys.join('、') }}
        </p>
        <p v-else class="text-hint">没有待保存的修改。</p>

        <p v-if="lastChanged.length" class="plugin-changed" data-test="plugins-changed">
          上次保存：{{ lastChanged.join('、') }}
        </p>

        <div class="form-actions">
          <button
            type="button"
            class="btn primary"
            data-test="plugins-save"
            :disabled="saveDisabled"
            @click="save"
          >
            {{ busy ? '保存中…' : '保存参数' }}
          </button>
          <button
            type="button"
            class="btn"
            data-test="plugins-refresh"
            :disabled="busy"
            @click="load"
          >
            刷新
          </button>
          <span class="hint">只提交改动字段；保存前会自动备份 .env。</span>
        </div>
        <p v-if="!available" class="text-hint" data-test="plugins-save-unavailable">
          当前不可保存：{{ catalog?.reason || '.env 不存在' }}
        </p>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped>
.plugins-page {
  display: grid;
  gap: var(--gap-card);
}

.plugins-page > .card + .card {
  margin-top: 0;
}

.plugin-guide {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  margin-bottom: 14px;
  border: 1px solid var(--accent);
  border-radius: var(--r-12);
  background: var(--accent-soft);
}

.plugin-guide p {
  margin: 0;
  color: var(--text-5);
  overflow-wrap: anywhere;
}

.plugin-group + .plugin-group {
  margin-top: 16px;
}

.plugin-group h3 {
  margin: 0;
  font-size: var(--fs-13);
}

.plugin-switch-list {
  display: grid;
  gap: 8px;
  margin-top: 8px;
}

.plugin-switch-row {
  display: grid;
  gap: 4px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.plugin-switch-row.is-core {
  opacity: 0.8;
}

.plugin-switch-body {
  display: grid;
  gap: 4px;
  min-width: 0;
  border: 0;
  margin: 0;
  padding: 0;
}

.plugin-switch-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.plugin-switch-desc {
  margin: 0;
  color: var(--text-6);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

fieldset.plugin-fields {
  border: 0;
  margin: 0;
  padding: 0;
  min-width: 0;
}

.plugin-field {
  display: grid;
  gap: 4px;
  align-content: start;
  min-width: 0;
}

.plugin-hint {
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}

.plugin-changed {
  margin: 12px 0 0;
  color: var(--text-5);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.plugin-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  overflow-wrap: anywhere;
}

.plugin-readonly {
  display: grid;
  gap: 10px;
}

.plugin-readonly-item {
  display: grid;
  gap: 4px;
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.plugin-readonly-item.disabled {
  opacity: 0.62;
}

.plugin-readonly-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.plugin-readonly-head strong {
  color: var(--ink);
}

.plugin-readonly-note {
  color: var(--text-6);
  font-size: var(--fs-13);
  overflow-wrap: anywhere;
}

.plugin-readonly-item small {
  color: var(--text-8);
  font-size: var(--fs-12);
  overflow-wrap: anywhere;
}
</style>
