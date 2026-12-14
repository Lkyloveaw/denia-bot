<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ApiError } from '../api/client'
import { useApi } from '../api/useApi'
import { useToast } from '../composables/useToast'
import AppButton from '../components/ui/AppButton.vue'
import AppSwitch from '../components/ui/AppSwitch.vue'
import Listbox from '../components/ui/Listbox.vue'
import SectionCard from '../components/ui/SectionCard.vue'
import type { ListboxOption } from '../components/ui/types'

type FieldType = 'bool' | 'int' | 'list' | 'string' | 'text'

type Slider = { min?: number; max?: number; step?: number }

type FieldSpec = {
  type: FieldType
  description?: string
  hint?: string
  default?: unknown
  options?: string[]
  labels?: string[]
  slider?: Slider
  required?: boolean
}

type PlatformTemplate = {
  name?: string
  items: Record<string, FieldSpec>
}

type ParserSchema = {
  fields: Record<string, FieldSpec>
  templates: Record<string, PlatformTemplate>
}

type ParserModel = {
  version: string
  general: Record<string, unknown>
  platforms: Record<string, Record<string, unknown>>
  secrets: Record<string, boolean>
  schema: ParserSchema
}

type DraftValue = string | boolean | string[]

type PlatformRow = {
  key: string
  title: string
  items: Record<string, FieldSpec>
  haystack: string
}

type FieldRow = {
  scope: string
  key: string
  spec: FieldSpec
}

const READ_ONLY = new Set(['require_at_in_group'])
const SECRET_NAMES = new Set(['cookies', 'snowluma_access_token', 'proxy'])
const MAX_LIST = 500
const MAX_TEXT = 32768

const api = useApi()
const toast = useToast()

const model = ref<ParserModel | null>(null)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const saveError = ref('')
const conflict = ref('')
const bulkMessage = ref('')
const savedMessage = ref('')

const general = ref<Record<string, DraftValue>>({})
const platforms = ref<Record<string, Record<string, DraftValue>>>({})
const baseline = ref<Record<string, string>>({})
const cleared = ref<string[]>([])
const listInputs = ref<Record<string, string>>({})

const query = ref('')
const onlyEnabled = ref(false)
const active = ref('general')

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function textOf(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function numberOf(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function parseSpec(raw: unknown): FieldSpec | null {
  if (!isRecord(raw)) return null
  const type = textOf(raw.type)
  if (type !== 'bool' && type !== 'int' && type !== 'list' && type !== 'string' && type !== 'text') {
    return null
  }
  const spec: FieldSpec = { type }
  if (typeof raw.description === 'string') spec.description = raw.description
  if (typeof raw.hint === 'string') spec.hint = raw.hint
  if (typeof raw.required === 'boolean') spec.required = raw.required
  if ('default' in raw) spec.default = raw.default
  if (Array.isArray(raw.options)) spec.options = raw.options.map((item) => String(item))
  if (Array.isArray(raw.labels)) spec.labels = raw.labels.map((item) => String(item))
  if (isRecord(raw.slider)) {
    spec.slider = {
      min: numberOf(raw.slider.min),
      max: numberOf(raw.slider.max),
      step: numberOf(raw.slider.step),
    }
  }
  return spec
}

function parseSchema(raw: unknown): ParserSchema {
  const root = isRecord(raw) ? raw : {}
  const fields: Record<string, FieldSpec> = {}
  for (const [key, value] of Object.entries(root)) {
    if (key === 'parsers_template') continue
    const spec = parseSpec(value)
    if (spec) fields[key] = spec
  }
  const templateRoot = isRecord(root.parsers_template) ? root.parsers_template : {}
  const rawTemplates = isRecord(templateRoot.templates) ? templateRoot.templates : {}
  const templates: Record<string, PlatformTemplate> = {}
  for (const [name, rawTemplate] of Object.entries(rawTemplates)) {
    const template = isRecord(rawTemplate) ? rawTemplate : {}
    const itemsRoot = isRecord(template.items) ? template.items : {}
    const items: Record<string, FieldSpec> = {}
    for (const [key, rawItem] of Object.entries(itemsRoot)) {
      const spec = parseSpec(rawItem)
      if (spec) items[key] = spec
    }
    templates[name] = {
      name: typeof template.name === 'string' ? template.name : undefined,
      items,
    }
  }
  return { fields, templates }
}

function parseModel(value: unknown): ParserModel {
  if (!isRecord(value)) throw new Error('解析器配置格式无效')
  const rawGeneral = isRecord(value.general) ? value.general : {}
  const rawPlatforms = isRecord(value.platforms) ? value.platforms : {}
  const platforms: Record<string, Record<string, unknown>> = {}
  for (const [key, entry] of Object.entries(rawPlatforms)) {
    if (isRecord(entry)) platforms[key] = entry
  }
  const secrets: Record<string, boolean> = {}
  if (isRecord(value.secrets)) {
    for (const [key, entry] of Object.entries(value.secrets)) {
      if (typeof entry === 'boolean') secrets[key] = entry
    }
  }
  return {
    version: textOf(value.version),
    general: rawGeneral,
    platforms,
    secrets,
    schema: parseSchema(value.schema),
  }
}

function fieldKey(scope: string, key: string): string {
  return scope === 'general' ? `general.${key}` : `${scope}.${key}`
}

function secretKey(scope: string, key: string): string {
  return scope === 'general' ? key : `${scope}.${key}`
}

function isSecretField(scope: string, key: string): boolean {
  const current = model.value
  return (
    SECRET_NAMES.has(key) ||
    (current !== null && Object.prototype.hasOwnProperty.call(current.secrets, secretKey(scope, key)))
  )
}

function isSecretFor(next: ParserModel, scope: string, key: string): boolean {
  return (
    SECRET_NAMES.has(key) ||
    Object.prototype.hasOwnProperty.call(next.secrets, secretKey(scope, key))
  )
}

function isReadOnly(scope: string, key: string): boolean {
  return scope === 'general' && READ_ONLY.has(key)
}

function isRequired(spec: FieldSpec): boolean {
  return spec.required === true || `${spec.description ?? ''}${spec.hint ?? ''}`.includes('必填')
}

function labelOf(spec: FieldSpec, key: string): string {
  return spec.description || key
}

function showsFieldTitle(scope: string, key: string, spec: FieldSpec): boolean {
  if (isSecretField(scope, key) || isReadOnly(scope, key)) return true
  return spec.type !== 'bool'
}

function toDraft(spec: FieldSpec, raw: unknown, scope: string, key: string, secret: boolean): DraftValue {
  if (secret) return ''
  let value = raw
  if (value === undefined || value === null) {
    value = scope !== 'general' && key === 'enable' ? false : spec.default
  }
  if (spec.type === 'bool') return value === true
  if (spec.type === 'list') {
    return Array.isArray(value)
      ? value.filter((item): item is string => typeof item === 'string')
      : []
  }
  if (spec.type === 'int') {
    if (typeof value === 'number' && Number.isFinite(value)) return String(value)
    if (typeof value === 'string' && value.trim() !== '') return value
    return ''
  }
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

function canonical(spec: FieldSpec, value: DraftValue): string {
  if (spec.type === 'bool') return value === true ? 'true' : 'false'
  if (spec.type === 'list') return JSON.stringify(Array.isArray(value) ? value : [])
  if (spec.type === 'int') {
    const text = String(value).trim()
    const parsed = Number(text)
    return text !== '' && Number.isFinite(parsed) ? String(parsed) : text
  }
  return String(value)
}

function applyModel(next: ParserModel): void {
  model.value = next
  const nextGeneral: Record<string, DraftValue> = {}
  const nextPlatforms: Record<string, Record<string, DraftValue>> = {}
  const nextBaseline: Record<string, string> = {}
  for (const [key, spec] of Object.entries(next.schema.fields)) {
    nextGeneral[key] = toDraft(spec, next.general[key], 'general', key, isSecretFor(next, 'general', key))
    nextBaseline[fieldKey('general', key)] = canonical(spec, nextGeneral[key])
  }
  for (const [name, template] of Object.entries(next.schema.templates)) {
    const values = next.platforms[name]
    if (!values) continue
    const drafts: Record<string, DraftValue> = {}
    for (const [key, spec] of Object.entries(template.items)) {
      drafts[key] = toDraft(spec, values[key], name, key, isSecretFor(next, name, key))
      nextBaseline[fieldKey(name, key)] = canonical(spec, drafts[key])
    }
    nextPlatforms[name] = drafts
  }
  general.value = nextGeneral
  platforms.value = nextPlatforms
  baseline.value = nextBaseline
  cleared.value = []
  listInputs.value = {}
  bulkMessage.value = ''
  if (active.value !== 'general' && !(active.value in nextPlatforms)) active.value = 'general'
}

const platformRows = computed<PlatformRow[]>(() => {
  const current = model.value
  if (!current) return []
  return Object.entries(current.schema.templates)
    .filter(([key]) => current.platforms[key] !== undefined)
    .map(([key, template]) => {
      const title = (template.name ?? key).replace(/解析器$/, '').trim() || key
      const extras =
        key === 'bilibili' || key === 'xhs' ? 'cookies cookie 登录凭据 扫码登录 二维码' : ''
      const haystack = [
        key,
        title,
        extras,
        ...Object.entries(template.items).flatMap(([itemKey, spec]) => [
          itemKey,
          spec.description ?? '',
          spec.hint ?? '',
        ]),
      ]
        .join(' ')
        .toLowerCase()
      return { key, title, items: template.items, haystack }
    })
})

const filteredPlatforms = computed<PlatformRow[]>(() => {
  const term = query.value.trim().toLowerCase()
  return platformRows.value.filter((row) => {
    if (onlyEnabled.value && platforms.value[row.key]?.enable !== true) return false
    return !term || row.haystack.includes(term)
  })
})

const enabledCount = computed(
  () => platformRows.value.filter((row) => platforms.value[row.key]?.enable === true).length,
)

const activeTitle = computed(() => {
  if (active.value === 'general') return '通用设置'
  return platformRows.value.find((row) => row.key === active.value)?.title ?? active.value
})

const activeFields = computed<FieldRow[]>(() => {
  const current = model.value
  if (!current) return []
  if (active.value === 'general') {
    return Object.entries(current.schema.fields).map(([key, spec]) => ({
      scope: 'general',
      key,
      spec,
    }))
  }
  const row = platformRows.value.find((item) => item.key === active.value)
  if (!row) return []
  return Object.entries(row.items).map(([key, spec]) => ({ scope: row.key, key, spec }))
})

function draftOf(scope: string, key: string): DraftValue {
  if (scope === 'general') return general.value[key] ?? ''
  return platforms.value[scope]?.[key] ?? ''
}

function setDraft(scope: string, key: string, value: DraftValue): void {
  if (scope === 'general') {
    general.value = { ...general.value, [key]: value }
    return
  }
  platforms.value = {
    ...platforms.value,
    [scope]: { ...(platforms.value[scope] ?? {}), [key]: value },
  }
}

function listValue(scope: string, key: string): string[] {
  const value = draftOf(scope, key)
  return Array.isArray(value) ? value : []
}

function numericDraft(scope: string, key: string, spec: FieldSpec): number {
  const value = Number(String(draftOf(scope, key)).trim())
  return Number.isFinite(value) ? value : (spec.slider?.min ?? 0)
}

function listInputValue(scope: string, key: string): string {
  return listInputs.value[fieldKey(scope, key)] ?? ''
}

function setListInput(scope: string, key: string, value: string): void {
  listInputs.value = { ...listInputs.value, [fieldKey(scope, key)]: value }
}

function addListItem(scope: string, key: string, spec: FieldSpec): void {
  const chunks = listInputValue(scope, key)
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean)
  if (!chunks.length) return
  const next = [...listValue(scope, key)]
  for (const chunk of chunks) {
    if (spec.options && !spec.options.includes(chunk)) continue
    if (next.includes(chunk)) continue
    if (next.length >= MAX_LIST) break
    next.push(chunk)
  }
  setDraft(scope, key, next)
  setListInput(scope, key, '')
}

function removeListItem(scope: string, key: string, index: number): void {
  const next = [...listValue(scope, key)]
  next.splice(index, 1)
  setDraft(scope, key, next)
}

function optionLabel(spec: FieldSpec, value: string, index: number): string {
  return spec.labels?.[index] ?? value
}

function remainingOptions(scope: string, key: string, spec: FieldSpec): ListboxOption[] {
  const current = listValue(scope, key)
  return (spec.options ?? [])
    .map((value, index) => ({ value, label: optionLabel(spec, value, index) }))
    .filter((option) => !current.includes(option.value))
}

function addOption(scope: string, key: string, value: string): void {
  const current = listValue(scope, key)
  if (current.includes(value) || current.length >= MAX_LIST) return
  setDraft(scope, key, [...current, value])
}

function selectOptions(spec: FieldSpec): ListboxOption[] {
  return (spec.options ?? []).map((value, index) => ({
    value,
    label: optionLabel(spec, value, index),
  }))
}

function secretConfigured(scope: string, key: string): boolean {
  return model.value?.secrets[secretKey(scope, key)] === true
}

function isCleared(scope: string, key: string): boolean {
  return cleared.value.includes(secretKey(scope, key))
}

function removeCleared(scope: string, key: string): void {
  const target = secretKey(scope, key)
  cleared.value = cleared.value.filter((item) => item !== target)
}

function setSecretValue(scope: string, key: string, value: string): void {
  setDraft(scope, key, value)
  if (value.trim() !== '') removeCleared(scope, key)
}

function toggleClear(scope: string, key: string, value: boolean): void {
  const target = secretKey(scope, key)
  if (value) {
    setDraft(scope, key, '')
    if (!cleared.value.includes(target)) cleared.value = [...cleared.value, target]
  } else {
    removeCleared(scope, key)
  }
}

function isFieldDirty(scope: string, key: string, spec: FieldSpec): boolean {
  if (isReadOnly(scope, key)) return false
  if (isSecretField(scope, key)) {
    return isCleared(scope, key) || String(draftOf(scope, key)).trim() !== ''
  }
  return canonical(spec, draftOf(scope, key)) !== (baseline.value[fieldKey(scope, key)] ?? '')
}

const dirtyCount = computed(() => {
  const current = model.value
  if (!current) return 0
  let count = 0
  for (const [key, spec] of Object.entries(current.schema.fields)) {
    if (isFieldDirty('general', key, spec)) count += 1
  }
  for (const row of platformRows.value) {
    for (const [key, spec] of Object.entries(row.items)) {
      if (isFieldDirty(row.key, key, spec)) count += 1
    }
  }
  return count
})

function validateField(scope: string, key: string, spec: FieldSpec): string | null {
  const label = labelOf(spec, key)
  const value = draftOf(scope, key)
  if (spec.type === 'int') {
    const text = String(value).trim()
    const parsed = Number(text)
    if (text === '' || !Number.isInteger(parsed)) return `${label}须为整数`
    const min = spec.slider?.min ?? 0
    const max = spec.slider?.max ?? 100000
    if (parsed < min || parsed > max) return `${label}须在 ${min} 到 ${max} 之间`
  }
  if (spec.type === 'list') {
    const list = listValue(scope, key)
    if (list.length > MAX_LIST) return `${label}最多 ${MAX_LIST} 项`
    if (list.some((item) => item.length > 4096)) return `${label}单项不能超过 4096 个字符`
    if (spec.options && list.some((item) => !spec.options?.includes(item))) {
      return `${label}包含不支持的选项`
    }
    if (scope === 'general' && (key === 'whitelist' || key === 'blacklist')) {
      if (list.some((item) => !/^(?:group|private):[1-9][0-9]*$/.test(item))) {
        return `${label}须为 group:群号 或 private:QQ号`
      }
    }
  }
  if (spec.type === 'string' || spec.type === 'text') {
    const text = String(value)
    if (text.length > MAX_TEXT) return `${label}内容过长`
    if (spec.options && (text === '' || !spec.options.includes(text))) return `${label}选项无效`
    if (scope === 'general' && key === 'clean_cron' && text.trim() !== '') {
      if (text.trim().split(/\s+/).length !== 5) return `${label}须为五段 Cron 表达式`
    }
  }
  return null
}

function buildValue(scope: string, key: string, spec: FieldSpec): unknown {
  if (spec.type === 'bool') return draftOf(scope, key) === true
  if (spec.type === 'int') return Number(String(draftOf(scope, key)).trim())
  if (spec.type === 'list') return [...listValue(scope, key)]
  return String(draftOf(scope, key))
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  conflict.value = ''
  savedMessage.value = ''
  try {
    applyModel(parseModel(await api.get<unknown>('/api/parser')))
  } catch (exc) {
    loadError.value = errorText(exc, '解析器设置加载失败')
  } finally {
    loading.value = false
  }
}

async function save(): Promise<void> {
  const current = model.value
  if (!current || saving.value) return
  saveError.value = ''
  conflict.value = ''
  const nextGeneral: Record<string, unknown> = {}
  const nextPlatforms: Record<string, Record<string, unknown>> = {}
  for (const [key, spec] of Object.entries(current.schema.fields)) {
    if (isReadOnly('general', key)) continue
    if (isSecretField('general', key)) {
      if (isCleared('general', key)) continue
      const value = String(draftOf('general', key))
      if (value.trim()) nextGeneral[key] = value
      continue
    }
    const error = validateField('general', key, spec)
    if (error) {
      saveError.value = error
      return
    }
    nextGeneral[key] = buildValue('general', key, spec)
  }
  for (const row of platformRows.value) {
    const changes: Record<string, unknown> = {}
    for (const [key, spec] of Object.entries(row.items)) {
      if (isSecretField(row.key, key)) {
        if (isCleared(row.key, key)) continue
        const value = String(draftOf(row.key, key))
        if (value.trim()) changes[key] = value
        continue
      }
      const error = validateField(row.key, key, spec)
      if (error) {
        saveError.value = error
        return
      }
      changes[key] = buildValue(row.key, key, spec)
    }
    nextPlatforms[row.key] = changes
  }
  saving.value = true
  try {
    const saved = await api.post<unknown>('/api/parser', {
      version: current.version,
      general: nextGeneral,
      platforms: nextPlatforms,
      clear_secrets: [...cleared.value],
    })
    applyModel(parseModel(saved))
    savedMessage.value = '已保存；重启机器人生效'
    toast.push('解析器设置已保存，重启机器人后生效', 'success')
  } catch (exc) {
    if (exc instanceof ApiError && exc.status === 409) {
      conflict.value = exc.message || '配置已被其他操作修改，请重新加载后再保存'
    } else {
      saveError.value = errorText(exc, '解析器设置保存失败')
    }
  } finally {
    saving.value = false
  }
}

function setAllEnabled(value: boolean): void {
  let changed = 0
  const next = { ...platforms.value }
  for (const row of platformRows.value) {
    if (!('enable' in row.items)) continue
    if ((next[row.key]?.enable === true) === value) continue
    next[row.key] = { ...(next[row.key] ?? {}), enable: value }
    changed += 1
  }
  platforms.value = next
  bulkMessage.value = changed
    ? `已把 ${changed} 个平台设为${value ? '开启' : '关闭'}，记得保存`
    : '平台开关已经是目标状态'
}

const tabKeys = computed(() => ['general', ...filteredPlatforms.value.map((row) => row.key)])

function chooseTab(key: string): void {
  active.value = key
}

function setOnlyEnabled(value: boolean): void {
  onlyEnabled.value = value
}

function onTabKeydown(event: KeyboardEvent, index: number): void {
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft' && event.key !== 'Home' && event.key !== 'End') {
    return
  }
  const keys = tabKeys.value
  if (!keys.length) return
  event.preventDefault()
  const nextIndex =
    event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? keys.length - 1
        : (index + (event.key === 'ArrowRight' ? 1 : -1) + keys.length) % keys.length
  const next = keys[nextIndex]
  if (!next) return
  active.value = next
  void nextTick(() => {
    document.getElementById(`parser-settings-tab-${next}`)?.focus()
  })
}

watch([query, onlyEnabled], () => {
  if (active.value !== 'general' && !filteredPlatforms.value.some((row) => row.key === active.value)) {
    active.value = 'general'
  }
})

onMounted(load)
</script>

<template>
  <div class="parsers-settings-page" data-test="parser-settings-page">
    <p v-if="loading && !model" class="notice" role="status">正在加载解析器设置…</p>
    <p v-else-if="loadError && !model" class="notice error" role="alert" data-test="parser-settings-load-error">
      {{ loadError }}
      <AppButton size="sm" @click="load">重试</AppButton>
    </p>

    <SectionCard
      v-else-if="model"
      title="解析器设置"
      description="按平台编辑触发规则、媒体处理与账号凭据；保存后重启机器人生效。"
      icon="⚙"
    >
      <template #actions>
        <span class="dirty-count" data-test="parser-settings-dirty">
          {{ dirtyCount ? `${dirtyCount} 项未保存改动` : '没有未保存改动' }}
        </span>
        <AppButton size="sm" :disabled="loading || saving" data-test="parser-settings-reload" @click="load">
          重新加载
        </AppButton>
        <AppButton
          size="sm"
          variant="primary"
          :disabled="saving || dirtyCount === 0"
          data-test="parser-settings-save"
          @click="save"
        >
          {{ saving ? '保存中…' : '保存设置' }}
        </AppButton>
      </template>

      <p v-if="loadError" class="notice error" role="alert" data-test="parser-settings-refresh-error">
        {{ loadError }}
      </p>
      <p v-if="conflict" class="notice error" role="alert" data-test="parser-settings-conflict">
        {{ conflict }}
        <AppButton size="sm" :disabled="loading" data-test="parser-settings-conflict-reload" @click="load">
          重新加载
        </AppButton>
      </p>
      <p v-if="saveError" class="notice error" role="alert" data-test="parser-settings-save-error">
        {{ saveError }}
      </p>
      <p v-if="savedMessage" class="notice" role="status" data-test="parser-settings-status">
        {{ savedMessage }}
      </p>

      <div class="toolbar">
        <input
          v-model="query"
          type="search"
          class="search"
          placeholder="搜索平台名称或设置项"
          aria-label="搜索平台或设置项"
          data-test="parser-settings-search"
        />
        <AppSwitch
          :model-value="onlyEnabled"
          label="只看已启用"
          data-test="parser-settings-only-enabled"
          @update:model-value="setOnlyEnabled"
        />
        <span class="hint" data-test="parser-settings-filter-state">
          显示 {{ filteredPlatforms.length }} / {{ platformRows.length }} 个平台；已启用
          {{ enabledCount }} 个。
        </span>
        <div class="bulk">
          <AppButton size="sm" data-test="parser-bulk-enable" @click="setAllEnabled(true)">
            全部启用
          </AppButton>
          <AppButton size="sm" data-test="parser-bulk-disable" @click="setAllEnabled(false)">
            全部关闭
          </AppButton>
        </div>
      </div>
      <p v-if="bulkMessage" class="notice" role="status" data-test="parser-bulk-status">
        {{ bulkMessage }}
      </p>

      <div class="tabs" role="tablist" aria-label="解析器设置分类">
        <button
          id="parser-settings-tab-general"
          type="button"
          class="tab"
          role="tab"
          :aria-selected="active === 'general'"
          data-test="parser-settings-tab-general"
          @click="chooseTab('general')"
          @keydown="onTabKeydown($event, 0)"
        >
          通用设置
        </button>
        <button
          v-for="(row, index) in filteredPlatforms"
          :id="`parser-settings-tab-${row.key}`"
          :key="row.key"
          type="button"
          class="tab"
          role="tab"
          :aria-selected="active === row.key"
          :data-test="`parser-settings-tab-${row.key}`"
          @click="chooseTab(row.key)"
          @keydown="onTabKeydown($event, index + 1)"
        >
          {{ row.title }}
          <span v-if="platforms[row.key]?.enable === true" class="tab-state" aria-label="已启用">●</span>
        </button>
      </div>
      <p v-if="!filteredPlatforms.length" class="hint" data-test="parser-settings-empty-filter">
        没有匹配的平台。
      </p>

      <div
        class="panel"
        role="tabpanel"
        :aria-labelledby="`parser-settings-tab-${active}`"
        :data-test="`parser-settings-panel-${active}`"
      >
        <div class="panel-head">
          <strong>{{ activeTitle }}</strong>
          <span v-if="active !== 'general'" class="badge" :class="{ ok: platforms[active]?.enable === true }">
            {{ platforms[active]?.enable === true ? '已启用' : '已关闭' }}
          </span>
        </div>

        <p v-if="!activeFields.length" class="hint">这里没有可编辑的设置。</p>
        <div v-else class="field-grid">
          <div
            v-for="field in activeFields"
            :key="`${field.scope}.${field.key}`"
            class="field"
            :class="{ dirty: isFieldDirty(field.scope, field.key, field.spec) }"
            :data-test="`parser-field-${field.scope}-${field.key}`"
          >
            <span v-if="showsFieldTitle(field.scope, field.key, field.spec)" class="field-title">
              {{ labelOf(field.spec, field.key) }}
              <span v-if="isRequired(field.spec)" class="required">必填</span>
              <span
                v-if="isFieldDirty(field.scope, field.key, field.spec)"
                class="dirty-dot"
                aria-label="未保存改动"
                >●</span
              >
            </span>

            <template v-if="isReadOnly(field.scope, field.key)">
              <label class="readonly-row">
                <input
                  type="checkbox"
                  role="switch"
                  :checked="draftOf(field.scope, field.key) === true"
                  disabled
                  :aria-label="labelOf(field.spec, field.key)"
                  :data-test="`parser-readonly-${field.scope}-${field.key}`"
                />
                <span>{{ draftOf(field.scope, field.key) === true ? '开启（只读）' : '关闭（只读）' }}</span>
              </label>
              <small class="hint">此选项由 QQ / OneBot 平台行为固定，不允许在面板修改。</small>
            </template>

            <template v-else-if="isSecretField(field.scope, field.key)">
              <input
                :value="String(draftOf(field.scope, field.key))"
                type="password"
                autocomplete="new-password"
                :aria-label="labelOf(field.spec, field.key)"
                :placeholder="
                  secretConfigured(field.scope, field.key)
                    ? '已配置；留空保持现有值'
                    : '未配置；输入新值以保存'
                "
                :data-test="`parser-secret-input-${field.scope}-${field.key}`"
                @input="setSecretValue(field.scope, field.key, ($event.target as HTMLInputElement).value)"
              />
              <div class="secret-row">
                <span
                  class="badge"
                  :class="{ ok: secretConfigured(field.scope, field.key) }"
                  :data-test="`parser-secret-status-${field.scope}-${field.key}`"
                >
                  {{
                    isCleared(field.scope, field.key)
                      ? '保存后清除'
                      : secretConfigured(field.scope, field.key)
                        ? '已配置'
                        : '未配置'
                  }}
                </span>
                <AppSwitch
                  v-if="secretConfigured(field.scope, field.key)"
                  :model-value="isCleared(field.scope, field.key)"
                  :label="`清除已保存的${labelOf(field.spec, field.key)}`"
                  :data-test="`parser-secret-clear-${field.scope}-${field.key}`"
                  @update:model-value="toggleClear(field.scope, field.key, $event)"
                />
              </div>
              <small class="hint">
                {{ field.spec.hint || '只写不读；留空保持现有值，勾选清除可删除已保存内容。' }}
              </small>
            </template>

            <template v-else-if="field.spec.type === 'bool'">
              <AppSwitch
                :model-value="draftOf(field.scope, field.key) === true"
                :label="labelOf(field.spec, field.key)"
                :data-test="`parser-bool-${field.scope}-${field.key}`"
                @update:model-value="setDraft(field.scope, field.key, $event)"
              />
              <small v-if="field.spec.hint" class="hint">{{ field.spec.hint }}</small>
            </template>

            <template v-else-if="field.spec.type === 'int'">
              <div class="int-row">
                <input
                  v-if="field.spec.slider"
                  type="range"
                  :min="field.spec.slider?.min ?? 0"
                  :max="field.spec.slider?.max ?? 100000"
                  :step="field.spec.slider?.step ?? 1"
                  :value="numericDraft(field.scope, field.key, field.spec)"
                  :aria-label="`${labelOf(field.spec, field.key)} 滑块`"
                  :data-test="`parser-slider-${field.scope}-${field.key}`"
                  @input="setDraft(field.scope, field.key, ($event.target as HTMLInputElement).value)"
                />
                <input
                  type="number"
                  :min="field.spec.slider?.min ?? 0"
                  :max="field.spec.slider?.max ?? 100000"
                  :step="field.spec.slider?.step ?? 1"
                  :value="String(draftOf(field.scope, field.key))"
                  :aria-label="labelOf(field.spec, field.key)"
                  :required="isRequired(field.spec)"
                  :data-test="`parser-int-${field.scope}-${field.key}`"
                  @input="setDraft(field.scope, field.key, ($event.target as HTMLInputElement).value)"
                />
              </div>
              <small class="hint">
                {{ field.spec.hint }}
                范围 {{ field.spec.slider?.min ?? 0 }}–{{ field.spec.slider?.max ?? 100000 }}。
              </small>
            </template>

            <template v-else-if="field.spec.type === 'list'">
              <div class="list-editor" :data-test="`parser-list-${field.scope}-${field.key}`">
                <div v-if="listValue(field.scope, field.key).length" class="chips">
                  <span
                    v-for="(item, index) in listValue(field.scope, field.key)"
                    :key="`${item}-${index}`"
                    class="chip"
                  >
                    {{ item }}
                    <button
                      type="button"
                      class="chip-remove"
                      :aria-label="`移除 ${item}`"
                      @click="removeListItem(field.scope, field.key, index)"
                    >
                      ×
                    </button>
                  </span>
                </div>
                <div v-else class="hint">尚未添加任何项。</div>
                <div v-if="field.spec.options?.length" class="option-add">
                  <AppButton
                    v-for="option in remainingOptions(field.scope, field.key, field.spec)"
                    :key="option.value"
                    size="sm"
                    @click="addOption(field.scope, field.key, option.value)"
                  >
                    + {{ option.label }}
                  </AppButton>
                </div>
                <div v-else class="list-add">
                  <input
                    :value="listInputValue(field.scope, field.key)"
                    :placeholder="'每行一项；回车添加'"
                    :aria-label="`${labelOf(field.spec, field.key)} 新增项`"
                    :data-test="`parser-list-input-${field.scope}-${field.key}`"
                    @input="setListInput(field.scope, field.key, ($event.target as HTMLInputElement).value)"
                    @keydown.enter.prevent="addListItem(field.scope, field.key, field.spec)"
                  />
                  <AppButton size="sm" @click="addListItem(field.scope, field.key, field.spec)">
                    添加
                  </AppButton>
                </div>
                <small class="hint">
                  {{ field.spec.hint }}
                  <span v-if="field.spec.options?.length">
                    可选：{{ (field.spec.options ?? []).join('、') }}；按优先顺序添加。
                  </span>
                </small>
              </div>
            </template>

            <template v-else-if="field.spec.type === 'string' && field.spec.options?.length">
              <div :data-test="`parser-select-${field.scope}-${field.key}`">
                <Listbox
                  :model-value="String(draftOf(field.scope, field.key))"
                  :options="selectOptions(field.spec)"
                  :label="labelOf(field.spec, field.key)"
                  @update:model-value="setDraft(field.scope, field.key, $event)"
                />
              </div>
              <small v-if="field.spec.hint" class="hint">{{ field.spec.hint }}</small>
            </template>

            <template v-else-if="field.spec.type === 'text'">
              <textarea
                rows="3"
                :value="String(draftOf(field.scope, field.key))"
                :aria-label="labelOf(field.spec, field.key)"
                :required="isRequired(field.spec)"
                :data-test="`parser-textarea-${field.scope}-${field.key}`"
                @input="setDraft(field.scope, field.key, ($event.target as HTMLInputElement).value)"
              />
              <small v-if="field.spec.hint" class="hint">{{ field.spec.hint }}</small>
            </template>

            <template v-else>
              <input
                type="text"
                :value="String(draftOf(field.scope, field.key))"
                :aria-label="labelOf(field.spec, field.key)"
                :required="isRequired(field.spec)"
                :data-test="`parser-input-${field.scope}-${field.key}`"
                @input="setDraft(field.scope, field.key, ($event.target as HTMLInputElement).value)"
              />
              <small v-if="field.spec.hint" class="hint">{{ field.spec.hint }}</small>
            </template>
          </div>
        </div>
      </div>
    </SectionCard>
  </div>
</template>

<style scoped>
.parsers-settings-page {
  display: grid;
  gap: var(--gap-grid);
}

.parsers-settings-page :deep(.card-head) {
  flex-wrap: wrap;
}

.parsers-settings-page :deep(.card-head > div:last-child) {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.dirty-count {
  color: var(--text-5);
  font-size: var(--fs-12);
  white-space: nowrap;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.search {
  flex: 1 1 220px;
  min-width: 180px;
}

.bulk {
  display: flex;
  gap: 6px;
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 14px 0;
  padding: 6px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-12);
  background: var(--surface-2);
}

.tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 32px;
  padding: 4px 12px;
  border: 1px solid transparent;
  border-radius: var(--r-9);
  background: transparent;
  color: var(--text-6);
  cursor: pointer;
  font-size: var(--fs-13);
}

.tab[aria-selected='true'] {
  border-color: var(--line-soft);
  background: var(--surface);
  color: var(--text-2);
}

.tab-state {
  color: var(--accent);
  font-size: 10px;
}

.panel {
  display: grid;
  gap: 12px;
}

.panel-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border: 1px solid var(--line-soft);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-6);
  font-size: var(--fs-12);
}

.badge.ok {
  color: var(--accent);
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
}

.field {
  display: grid;
  align-content: start;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--line-faint);
  border-radius: var(--r-9);
  background: var(--surface-2);
  min-width: 0;
}

.field.dirty {
  border-color: var(--accent);
}

.field-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-5);
  font-size: var(--fs-13);
  font-weight: 600;
}

.dirty-dot {
  color: var(--accent);
  font-size: 9px;
}

.required {
  padding: 0 5px;
  border: 1px solid var(--danger-border, var(--line-soft));
  border-radius: 999px;
  color: var(--danger, var(--warn));
  font-size: 10px;
  font-weight: 400;
}

.field input[type='text'],
.field input[type='number'],
.field input[type='password'],
.field textarea,
.list-add input,
.search {
  width: 100%;
  min-height: var(--control-h);
  padding: 8px 10px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-9);
  background: var(--surface);
  color: var(--text-2);
}

.field textarea {
  min-height: 84px;
  resize: vertical;
}

.int-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.int-row input[type='range'] {
  flex: 1 1 auto;
}

.int-row input[type='number'] {
  flex: 0 0 110px;
}

.secret-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.readonly-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--text-5);
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 4px 2px 9px;
  border: 1px solid var(--line-soft);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text-4);
  font-size: var(--fs-12);
}

.chip-remove {
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--text-5);
  cursor: pointer;
  line-height: 1;
}

.chip-remove:hover {
  background: var(--surface-hover);
  color: var(--danger, var(--warn));
}

.option-add {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.list-add {
  display: flex;
  align-items: center;
  gap: 8px;
}

.list-editor {
  display: grid;
  gap: 8px;
}

.hint {
  color: var(--text-6);
  font-size: var(--fs-12);
  line-height: 1.5;
}

@media (max-width: 700px) {
  .toolbar {
    align-items: stretch;
  }

  .bulk {
    width: 100%;
  }

  .bulk .btn {
    flex: 1;
  }

  .list-add {
    align-items: stretch;
  }
}
</style>
