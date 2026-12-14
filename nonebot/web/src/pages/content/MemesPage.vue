<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useSessionStore } from '../../stores/session'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import AppSwitch from '../../components/ui/AppSwitch.vue'
import Drawer from '../../components/ui/Drawer.vue'
import SectionCard from '../../components/ui/SectionCard.vue'

type MemeImage = {
  id: string
  mime: string
  tags: string
  weight: number
  source: string
}

type MemeCategory = {
  id: string
  name: string
  description: string
  images: MemeImage[]
}

type MemeRules = {
  enabled: boolean
  disabled_scopes: string[]
}

type MemesResponse = {
  categories?: unknown
  rules?: unknown
}

type MetadataResponse = { images?: unknown }

type ImportResult = {
  imported: number
  skipped: number
  failed: number
  categories: number
  errors: string[]
  more: boolean
}

type AutoTagResult = {
  updated: number
  categories: number
}

const EMOTIONS = ['开心', '平静', '无语', '生气', '惊讶', '委屈']
const MAX_UPLOAD = 20 * 1024 * 1024
const api = useApi()
const session = useSessionStore()
const toast = useToast()
const { ask } = useConfirm()

const categories = ref<MemeCategory[]>([])
const rules = ref<MemeRules>({ enabled: true, disabled_scopes: [] })
const selectedId = ref('')
const loading = ref(true)
const loadError = ref('')
const search = ref('')
const selectedImages = ref<Set<string>>(new Set())
const batchTags = ref('')
const batchWeight = ref<string | number>('')
const batchBusy = ref(false)
const uploadBusy = ref(false)
const importBusy = ref(false)
const importReceipt = ref('')
const importError = ref('')
const importErrors = ref<string[]>([])
const autoTagBusy = ref(false)
const autoTagReceipt = ref('')
const autoTagError = ref('')
const dragging = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const categoryOpen = ref(false)
const categoryBusy = ref(false)
const categoryError = ref('')
const editingId = ref('')
const categoryName = ref('')
const categoryDescription = ref('')

const rulesOpen = ref(false)
const rulesBusy = ref(false)
const rulesError = ref('')
const rulesEnabled = ref(true)
const rulesScopes = ref('')

const selected = computed(
  () => categories.value.find((category) => category.id === selectedId.value) ?? null,
)
const visibleImages = computed(() => {
  const images = selected.value?.images ?? []
  const needle = search.value.trim().toLowerCase()
  if (!needle) return images
  return images.filter(
    (image) =>
      image.tags.toLowerCase().includes(needle) ||
      String(image.weight).includes(needle) ||
      image.source.toLowerCase().includes(needle),
  )
})
const selectedCount = computed(() => selectedImages.value.size)
const allVisibleSelected = computed(
  () =>
    visibleImages.value.length > 0 &&
    visibleImages.value.every((image) => selectedImages.value.has(image.id)),
)
const canApplyBatch = computed(
  () => selectedCount.value > 0 && (batchTags.value.trim() !== '' || String(batchWeight.value).trim() !== ''),
)
const totalImages = computed(() =>
  categories.value.reduce((sum, category) => sum + category.images.length, 0),
)
const bulkBusy = computed(
  () => importBusy.value || autoTagBusy.value || uploadBusy.value || batchBusy.value,
)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function cleanText(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value.trim() : fallback
}

function parseWeight(value: unknown): number {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) ? Math.min(5, Math.max(0.1, number)) : 1
}

function parseImage(value: unknown): MemeImage | null {
  if (!isRecord(value)) return null
  const id = cleanText(value.id)
  if (!id) return null
  return {
    id,
    mime: cleanText(value.mime, 'image/png'),
    tags: cleanText(value.tags),
    weight: parseWeight(value.weight),
    source: cleanText(value.source),
  }
}

function parseCategory(value: unknown): MemeCategory | null {
  if (!isRecord(value)) return null
  const id = cleanText(value.id)
  const name = cleanText(value.name)
  if (!id || !name) return null
  const images = Array.isArray(value.images)
    ? value.images.map(parseImage).filter((image): image is MemeImage => image !== null)
    : []
  return { id, name, description: cleanText(value.description), images }
}

function parseRules(value: unknown): MemeRules {
  if (!isRecord(value)) return { enabled: true, disabled_scopes: [] }
  const scopes = Array.isArray(value.disabled_scopes)
    ? value.disabled_scopes.filter((scope): scope is string => typeof scope === 'string')
    : []
  return { enabled: value.enabled !== false, disabled_scopes: scopes }
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

function readCount(value: unknown): number {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) && number > 0 ? Math.trunc(number) : 0
}

function readTexts(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string' && item.trim() !== '')
    : []
}

function replaceCategory(next: MemeCategory): void {
  const index = categories.value.findIndex((category) => category.id === next.id)
  if (index >= 0) categories.value.splice(index, 1, next)
  else categories.value.push(next)
}

function selectCategory(category: MemeCategory): void {
  selectedId.value = category.id
  selectedImages.value = new Set()
  search.value = ''
}

function toggleImage(id: string): void {
  const next = new Set(selectedImages.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedImages.value = next
}

function toggleAll(): void {
  if (allVisibleSelected.value) {
    selectedImages.value = new Set()
    return
  }
  selectedImages.value = new Set(visibleImages.value.map((image) => image.id))
}

function toggleEmotion(emotion: string): void {
  const tag = `情绪:${emotion}`
  const tags = batchTags.value
    .split(/[,，、\n]+/)
    .map((part) => part.trim())
    .filter(Boolean)
  const index = tags.indexOf(tag)
  if (index >= 0) tags.splice(index, 1)
  else tags.push(tag)
  batchTags.value = tags.join(', ')
}

function hasEmotion(emotion: string): boolean {
  return batchTags.value
    .split(/[,，、\n]+/)
    .map((part) => part.trim())
    .includes(`情绪:${emotion}`)
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const data = await api.get<MemesResponse>('/api/memes')
    const list = Array.isArray(data.categories)
      ? data.categories.map(parseCategory).filter((item): item is MemeCategory => item !== null)
      : []
    categories.value = list
    rules.value = parseRules(data.rules)
    if (!list.some((category) => category.id === selectedId.value)) {
      selectedId.value = list[0]?.id ?? ''
    }
    selectedImages.value = new Set()
  } catch (exc) {
    loadError.value = errorText(exc, '表情包加载失败')
  } finally {
    loading.value = false
  }
}

async function applyBatch(): Promise<void> {
  if (!canApplyBatch.value) return
  const tags = batchTags.value.trim()
  const weight = String(batchWeight.value).trim()
  if (weight) {
    const numeric = Number(weight)
    if (!Number.isFinite(numeric) || numeric < 0.1 || numeric > 5) {
      toast.push('权重须在 0.1 到 5 之间', 'error')
      return
    }
  }
  batchBusy.value = true
  try {
    const ids = [...selectedImages.value]
    const updated: MemeImage[] = []
    for (let start = 0; start < ids.length; start += 200) {
      const items = ids.slice(start, start + 200).map((id) => ({
        id,
        ...(tags ? { tags } : {}),
        ...(weight ? { weight: Number(weight) } : {}),
      }))
      const data = await api.post<MetadataResponse>('/api/memes/metadata/batch', { items })
      if (Array.isArray(data.images)) {
        updated.push(
          ...data.images.map(parseImage).filter((image): image is MemeImage => image !== null),
        )
      }
    }
    const byId = new Map(updated.map((image) => [image.id, image]))
    for (const category of categories.value) {
      category.images = category.images.map((image) => {
        const next = byId.get(image.id)
        return next ? { ...image, ...next } : image
      })
    }
    selectedImages.value = new Set()
    batchTags.value = ''
    batchWeight.value = ''
    toast.push(`已更新 ${updated.length} 张图片`, 'success')
  } catch (exc) {
    toast.push(errorText(exc, '批量保存失败'), 'error')
  } finally {
    batchBusy.value = false
  }
}

async function importTree(): Promise<void> {
  if (bulkBusy.value) return
  importBusy.value = true
  importReceipt.value = ''
  importError.value = ''
  importErrors.value = []
  try {
    const data = await api.post<Partial<ImportResult> & { errors?: unknown }>('/api/memes/import', {})
    const imported = readCount(data.imported)
    const skipped = readCount(data.skipped)
    const failed = readCount(data.failed)
    const categoryCount = readCount(data.categories)
    const errors = readTexts(data.errors)
    importErrors.value = errors
    const parts = [
      `导入 ${imported} 张`,
      `跳过重复 ${skipped} 张`,
      `新建 ${categoryCount} 个分类`,
    ]
    if (failed) {
      parts.push(
        `失败 ${failed} 条${errors.length && failed > errors.length ? `（显示前 ${errors.length} 条）` : ''}`,
      )
    }
    if (data.more === true) parts.push('已达到单次新增上限，可再次导入继续')
    importReceipt.value = parts.join('；')
    toast.push(imported ? `已导入 ${imported} 张表情包` : '没有可导入的新图片', imported ? 'success' : 'info')
    await load()
  } catch (exc) {
    const message = errorText(exc, '未知错误')
    importError.value = `导入失败：${message}`
    toast.push(importError.value, 'error')
  } finally {
    importBusy.value = false
  }
}

async function autoTag(category?: MemeCategory): Promise<void> {
  if (bulkBusy.value) return
  autoTagBusy.value = true
  autoTagReceipt.value = ''
  autoTagError.value = ''
  try {
    const data = await api.post<Partial<AutoTagResult>>(
      '/api/memes/auto-tag',
      category ? { category: category.id } : {},
    )
    const updated = readCount(data.updated)
    const categoryCount = readCount(data.categories)
    autoTagReceipt.value = `已重新标注 ${updated} 张，覆盖 ${categoryCount} 个分类${
      category ? `（${category.name}）` : ''
    }`
    toast.push(autoTagReceipt.value, 'success')
    await load()
  } catch (exc) {
    const message = errorText(exc, '未知错误')
    autoTagError.value = `标注失败：${message}`
    toast.push(autoTagError.value, 'error')
  } finally {
    autoTagBusy.value = false
  }
}

function pickFiles(): void {
  fileInput.value?.click()
}

function onFileInput(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = [...(input.files ?? [])]
  input.value = ''
  void uploadList(files)
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  void uploadList([...(event.dataTransfer?.files ?? [])])
}

async function uploadList(files: File[]): Promise<void> {
  if (!files.length) return
  const category = selected.value
  if (!category) {
    toast.push('请先选择一套表情包', 'error')
    return
  }
  const categoryId = category.id
  uploadBusy.value = true
  let uploaded = 0
  let failed = 0
  let firstError = ''
  try {
    for (const file of files) {
      if (file.size > MAX_UPLOAD) {
        failed += 1
        firstError ||= `${file.name} 超过 20 MB`
        continue
      }
      try {
        const response = await fetch(
          `/api/memes/image?category=${encodeURIComponent(categoryId)}`,
          {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
              'Content-Type': file.type || 'application/octet-stream',
              'X-CSRF-Token': session.csrf,
            },
            body: file,
          },
        )
        const raw = await response.text()
        let detail = ''
        if (raw) {
          try {
            const data = JSON.parse(raw) as unknown
            if (isRecord(data)) detail = cleanText(data.detail)
          } catch {
            detail = ''
          }
        }
        if (!response.ok) {
          throw new Error(
            response.status === 401
              ? '登录已过期，请重新登录'
              : detail || `${file.name} 上传失败`,
          )
        }
        uploaded += 1
      } catch (exc) {
        failed += 1
        firstError ||= errorText(exc, `${file.name} 上传失败`)
      }
    }
    if (uploaded) {
      try {
        await load()
      } catch (exc) {
        loadError.value = errorText(exc, '上传成功，但列表刷新失败')
      }
      toast.push(`已上传 ${uploaded} 张图片`, 'success')
    }
    if (failed) {
      toast.push(`有 ${failed} 张上传失败：${firstError}`, 'error')
    }
  } finally {
    uploadBusy.value = false
  }
}

function openCategory(category?: MemeCategory): void {
  editingId.value = category?.id ?? ''
  categoryName.value = category?.name ?? ''
  categoryDescription.value = category?.description ?? ''
  categoryError.value = ''
  categoryOpen.value = true
}

async function saveCategory(): Promise<void> {
  categoryBusy.value = true
  categoryError.value = ''
  try {
    const result = await api.post<{ id?: unknown }>('/api/memes/category', {
      id: editingId.value || undefined,
      name: categoryName.value.trim(),
      description: categoryDescription.value.trim(),
    })
    const id = cleanText(result.id)
    const wasEditing = Boolean(editingId.value)
    categoryOpen.value = false
    toast.push(wasEditing ? '分类已更新' : '分类已创建', 'success')
    try {
      await load()
      if (id && categories.value.some((category) => category.id === id)) selectedId.value = id
    } catch (exc) {
      loadError.value = errorText(exc, '保存成功，但列表刷新失败')
    }
  } catch (exc) {
    categoryError.value = errorText(exc, '分类保存失败')
  } finally {
    categoryBusy.value = false
  }
}

async function removeCategory(category: MemeCategory): Promise<void> {
  const ok = await ask({
    title: '删除分类',
    message: `删除「${category.name}」及其中 ${category.images.length} 张图片？`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    await api.post('/api/memes/category/delete', { id: category.id })
  } catch (exc) {
    toast.push(errorText(exc, '删除失败'), 'error')
    return
  }
  toast.push('分类已删除', 'success')
  try {
    await load()
  } catch (exc) {
    loadError.value = errorText(exc, '删除成功，但列表刷新失败')
  }
}

async function removeImage(image: MemeImage): Promise<void> {
  const ok = await ask({
    title: '删除图片',
    message: '删除后无法恢复，确定继续？',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  try {
    await api.post('/api/memes/image/delete', { id: image.id })
  } catch (exc) {
    toast.push(errorText(exc, '删除失败'), 'error')
    return
  }
  toast.push('图片已删除', 'success')
  try {
    await load()
  } catch (exc) {
    loadError.value = errorText(exc, '删除成功，但列表刷新失败')
  }
}

function openRules(): void {
  rulesEnabled.value = rules.value.enabled
  rulesScopes.value = rules.value.disabled_scopes.join('\n')
  rulesError.value = ''
  rulesOpen.value = true
}

async function saveRules(): Promise<void> {
  rulesBusy.value = true
  rulesError.value = ''
  try {
    const scopes = rulesScopes.value
      .split(/[\s,，]+/)
      .map((scope) => scope.trim())
      .filter(Boolean)
    const data = await api.post<unknown>('/api/memes/rules', {
      enabled: rulesEnabled.value,
      disabled_scopes: scopes,
    })
    rules.value = parseRules(data)
    rulesOpen.value = false
    toast.push('会话规则已保存', 'success')
  } catch (exc) {
    rulesError.value = errorText(exc, '规则保存失败')
  } finally {
    rulesBusy.value = false
  }
}

onMounted(async () => {
  await load()
  await nextTick()
})
</script>

<template>
  <section class="meme-page" data-test="memes-page">
    <p v-if="loadError" class="error" role="alert">
      {{ loadError }}
      <AppButton size="sm" @click="load">重试</AppButton>
    </p>

    <SectionCard
      title="表情库"
      :description="`${categories.length} 套 / ${totalImages} 张图片；分类即套，标签可标注情绪。`"
      icon="☺"
    >
      <template #actions>
        <AppButton size="sm" :disabled="loading" @click="load">刷新</AppButton>
        <AppButton size="sm" @click="openCategory()">新建套</AppButton>
        <AppButton size="sm" @click="openRules">会话规则</AppButton>
      </template>

      <div class="bulk-tools">
        <div class="bulk-actions">
          <AppButton
            size="sm"
            variant="primary"
            data-test="meme-import"
            :disabled="bulkBusy || loading"
            @click="importTree"
          >
            {{ importBusy ? '扫描中…' : '一键导入全部表情包' }}
          </AppButton>
          <AppButton
            size="sm"
            data-test="meme-auto-tag"
            :disabled="bulkBusy || loading"
            @click="autoTag()"
          >
            {{ autoTagBusy ? '标注中…' : '重新自动标注' }}
          </AppButton>
          <span class="text-hint">
            扫描 nonebot/data/stickers：按文件夹建分类并自动生成标签与权重；重复图片会跳过。
          </span>
        </div>
        <p v-if="importReceipt" class="notice" data-test="meme-import-receipt" role="status">
          {{ importReceipt }}
        </p>
        <p v-if="importError" class="notice error" data-test="meme-import-error" role="alert">
          {{ importError }}
        </p>
        <ul v-if="importErrors.length" class="bulk-errors" data-test="meme-import-errors">
          <li v-for="(item, index) in importErrors" :key="index">{{ item }}</li>
        </ul>
        <p v-if="autoTagReceipt" class="notice" data-test="meme-auto-tag-receipt" role="status">
          {{ autoTagReceipt }}
        </p>
        <p v-if="autoTagError" class="notice error" data-test="meme-auto-tag-error" role="alert">
          {{ autoTagError }}
        </p>
      </div>

      <div class="meme-layout">
        <aside class="sets" aria-label="表情包套">
          <p v-if="loading" class="hint">加载中…</p>
          <p v-else-if="!categories.length" class="hint">还没有套，先新建一套。</p>
          <button
            v-for="category in categories"
            :key="category.id"
            type="button"
            class="set-row"
            :class="{ active: category.id === selectedId }"
            :aria-pressed="category.id === selectedId"
            @click="selectCategory(category)"
          >
            <span class="set-name">{{ category.name }}</span>
            <span class="set-count">{{ category.images.length }}</span>
          </button>
        </aside>

        <div class="library">
          <template v-if="selected">
            <header class="library-head">
              <div>
                <h3>{{ selected.name }}</h3>
                <p class="hint">{{ selected.description || '未填写适用场景' }}</p>
              </div>
              <div class="library-actions">
                <AppButton
                  size="sm"
                  data-test="meme-auto-tag-category"
                  :disabled="bulkBusy || loading"
                  @click="autoTag(selected)"
                >
                  {{ autoTagBusy ? '标注中…' : '自动标注' }}
                </AppButton>
                <AppButton size="sm" @click="openCategory(selected)">编辑套</AppButton>
                <AppButton size="sm" variant="danger" @click="removeCategory(selected)">
                  删除套
                </AppButton>
              </div>
            </header>

            <div class="upload-row">
              <input
                ref="fileInput"
                class="file-input"
                type="file"
                accept="image/png,image/jpeg,image/gif,image/webp"
                multiple
                data-test="meme-file"
                @change="onFileInput"
              />
              <button
                type="button"
                class="dropzone"
                :class="{ dragging }"
                :disabled="uploadBusy || bulkBusy"
                data-test="meme-upload"
                @click="pickFiles"
                @dragover.prevent="dragging = true"
                @dragleave="dragging = false"
                @drop.prevent="onDrop"
              >
                <strong>{{ uploadBusy ? '上传中…' : '拖入或点击上传' }}</strong>
                <span>PNG / JPEG / GIF / WebP，单张 ≤ 20 MB</span>
              </button>
            </div>

            <div class="toolbar">
              <input v-model="search" type="search" placeholder="搜索标签、权重或来源" aria-label="搜索图片" />
              <label class="select-all">
                <input
                  type="checkbox"
                  :checked="allVisibleSelected"
                  :disabled="!visibleImages.length"
                  @change="toggleAll"
                />
                全选当前
              </label>
              <span class="hint">已选 {{ selectedCount }} 张</span>
            </div>

            <div v-if="selectedCount" class="batch-bar" data-test="meme-batch">
              <div class="emotions" aria-label="情绪快捷标签">
                <button
                  v-for="emotion in EMOTIONS"
                  :key="emotion"
                  type="button"
                  class="chip"
                  :class="{ active: hasEmotion(emotion) }"
                  @click="toggleEmotion(emotion)"
                >
                  {{ emotion }}
                </button>
              </div>
              <input v-model="batchTags" type="text" placeholder="标签，如 角色:守岸人, 情绪:开心" aria-label="批量标签" />
              <input v-model="batchWeight" type="number" min="0.1" max="5" step="0.1" placeholder="权重 0.1–5" aria-label="批量权重" />
              <AppButton variant="primary" :disabled="!canApplyBatch || batchBusy || bulkBusy" @click="applyBatch">
                {{ batchBusy ? '保存中…' : '应用到所选' }}
              </AppButton>
            </div>

            <p v-if="!visibleImages.length" class="hint empty">
              {{ search ? '没有匹配的图片。' : '这套还没有图片，上传第一张吧。' }}
            </p>
            <div v-else class="grid" data-test="meme-grid">
              <article
                v-for="image in visibleImages"
                :key="image.id"
                class="meme"
                :class="{ selected: selectedImages.has(image.id) }"
                data-test="meme-card"
              >
                <label class="pick">
                  <input
                    type="checkbox"
                    :checked="selectedImages.has(image.id)"
                    :aria-label="`选择 ${image.id}`"
                    @change="toggleImage(image.id)"
                  />
                </label>
                <img :src="`/api/memes/image/${image.id}`" :alt="image.tags || '表情包'" loading="lazy" />
                <div class="meta">
                  <span class="weight">×{{ image.weight.toFixed(2) }}</span>
                  <span class="tags">{{ image.tags || '无标签' }}</span>
                  <span v-if="image.source" class="source">{{ image.source }}</span>
                </div>
                <button type="button" class="remove" aria-label="删除图片" @click="removeImage(image)">
                  ×
                </button>
              </article>
            </div>
          </template>
          <p v-else class="hint empty">选择左侧一套表情包开始管理。</p>
        </div>
      </div>
    </SectionCard>

    <Drawer :open="categoryOpen" :title="editingId ? '编辑套' : '新建套'" @close="categoryOpen = false">
      <form class="drawer-form" @submit.prevent="saveCategory">
        <AppField id="meme-category-name" label="套名">
          <input id="meme-category-name" v-model="categoryName" maxlength="40" required />
        </AppField>
        <AppField id="meme-category-desc" label="适用场景" hint="例如：庆祝好消息">
          <input id="meme-category-desc" v-model="categoryDescription" maxlength="300" />
        </AppField>
        <p v-if="categoryError" class="error" role="alert">{{ categoryError }}</p>
        <div class="drawer-actions">
          <AppButton @click="categoryOpen = false">取消</AppButton>
          <AppButton type="submit" variant="primary" :disabled="categoryBusy || !categoryName.trim()">
            {{ categoryBusy ? '保存中…' : '保存' }}
          </AppButton>
        </div>
      </form>
    </Drawer>

    <Drawer :open="rulesOpen" title="会话规则" @close="rulesOpen = false">
      <form class="drawer-form" @submit.prevent="saveRules">
        <AppSwitch v-model="rulesEnabled" label="启用表情包自动选用" />
        <AppField
          id="meme-disabled-scopes"
          label="禁用会话"
          hint="每行一个，格式 group:群号 或 private:QQ号"
        >
          <textarea id="meme-disabled-scopes" v-model="rulesScopes" rows="5" />
        </AppField>
        <p v-if="rulesError" class="error" role="alert">{{ rulesError }}</p>
        <div class="drawer-actions">
          <AppButton @click="rulesOpen = false">取消</AppButton>
          <AppButton type="submit" variant="primary" :disabled="rulesBusy">
            {{ rulesBusy ? '保存中…' : '保存规则' }}
          </AppButton>
        </div>
      </form>
    </Drawer>
  </section>
</template>

<style scoped>
.meme-page {
  display: grid;
  gap: 16px;
}
.bulk-tools {
  display: grid;
  gap: 8px;
  margin-top: 14px;
}
.bulk-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.bulk-actions .text-hint {
  flex: 1 1 260px;
}
.bulk-errors {
  margin: 0;
  padding-left: 18px;
  color: var(--bad);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.meme-layout {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 16px;
  margin-top: 14px;
}
.sets {
  display: grid;
  align-content: start;
  gap: 6px;
  padding-right: 12px;
  border-right: 1px solid var(--line);
}
.set-row {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
}
.set-row:hover {
  background: var(--hover);
}
.set-row.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.set-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.set-count {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.library {
  min-width: 0;
}
.library-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px;
  align-items: start;
}
.library-head h3 {
  margin: 0 0 4px;
  font-size: 17px;
}
.library-actions {
  display: flex;
  gap: 6px;
}
.upload-row {
  margin: 12px 0;
}
.file-input {
  display: none;
}
.dropzone {
  display: grid;
  gap: 4px;
  width: 100%;
  padding: 18px;
  border: 1px dashed var(--line-strong);
  border-radius: 10px;
  background: var(--surface-2);
  color: var(--muted);
  cursor: pointer;
}
.dropzone strong {
  color: var(--text);
  font-weight: 600;
}
.dropzone:hover:not(:disabled),
.dropzone.dragging {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 12px;
}
.toolbar input[type='search'] {
  flex: 1 1 220px;
  min-width: 0;
  padding: 8px 10px;
}
.select-all {
  display: flex;
  gap: 6px;
  align-items: center;
  white-space: nowrap;
}
.batch-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 10px;
  margin-bottom: 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.batch-bar input[type='text'] {
  flex: 1 1 260px;
}
.batch-bar input[type='number'] {
  width: 110px;
}
.emotions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.chip {
  padding: 4px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--text);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}
.meme {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.meme.selected {
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent);
}
.meme img {
  display: block;
  width: 100%;
  aspect-ratio: 1;
  object-fit: contain;
  background: var(--surface);
}
.pick {
  position: absolute;
  top: 7px;
  left: 7px;
  z-index: 1;
  padding: 2px 4px;
  border-radius: 6px;
  background: var(--surface);
}
.meta {
  display: grid;
  gap: 2px;
  padding: 8px;
  font-size: 12px;
}
.weight {
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}
.tags,
.source {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
}
.remove {
  position: absolute;
  top: 5px;
  right: 5px;
  width: 24px;
  height: 24px;
  border: 1px solid var(--line);
  border-radius: 50%;
  background: var(--surface);
  color: var(--muted);
  cursor: pointer;
}
.remove:hover {
  color: var(--bad);
}
.empty {
  padding: 32px 8px;
  text-align: center;
}
.drawer-form {
  display: grid;
  gap: 14px;
}
.drawer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.error {
  color: var(--bad);
}
textarea {
  min-height: 110px;
  resize: vertical;
}
@media (max-width: 760px) {
  .meme-layout {
    grid-template-columns: 1fr;
  }
  .sets {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding: 0 0 10px;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }
  .set-row {
    width: auto;
    flex: 0 0 auto;
  }
  .grid {
    grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  }
}
</style>
