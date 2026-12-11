<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/client'
import { useApi } from '../../api/useApi'
import { useSessionStore } from '../../stores/session'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import Dropzone from '../../components/ui/Dropzone.vue'
import SectionCard from '../../components/ui/SectionCard.vue'

type FormatInfo = {
  format: string
  label: string
  available: boolean
  reason: string | null
}

type FileItem = {
  id: string
  name: string
  kind: string
  size: number
  created_at: string
  download_url: string
  previewable: boolean
}

type DocumentItem = {
  id: string
  name: string
  kind: string
  size: number
  created_at: string
  download_url: string
}

type FilesResponse = {
  files?: unknown
  formats?: { read?: unknown; generate?: unknown }
  retention_days?: unknown
}

type DocumentsResponse = {
  documents?: unknown
  formats?: unknown
  retention_days?: unknown
}

type PreviewResponse = {
  file?: unknown
  text?: unknown
  truncated?: unknown
}

const MAX_FILE = 10 * 1024 * 1024
const ACCEPT = '.txt,.md,.markdown,.html,.htm,.csv,.docx,.pptx,.xlsx'
const DEFAULT_FORMATS: FormatInfo[] = [
  { format: 'txt', label: '纯文本', available: true, reason: null },
  { format: 'md', label: 'Markdown', available: true, reason: null },
  { format: 'html', label: 'HTML', available: true, reason: null },
  { format: 'csv', label: 'CSV', available: true, reason: null },
  { format: 'docx', label: 'Word DOCX', available: true, reason: null },
  { format: 'pptx', label: 'PowerPoint PPTX', available: true, reason: null },
  { format: 'xlsx', label: 'Excel XLSX', available: true, reason: null },
]
const KIND_LABELS: Record<string, string> = {
  text: '纯文本',
  markdown: 'Markdown',
  html: 'HTML',
  csv: 'CSV',
  docx: 'Word',
  pptx: 'PowerPoint',
  xlsx: 'Excel',
}

const api = useApi()
const session = useSessionStore()
const toast = useToast()
const { ask } = useConfirm()

const loading = ref(true)
const loadError = ref('')
const uploading = ref(false)
const uploadMessage = ref('')
const deleting = ref('')
const previewBusy = ref('')
const preview = ref<{ id: string; name: string; text: string; truncated: boolean } | null>(null)
const files = ref<FileItem[]>([])
const documents = ref<DocumentItem[]>([])
const readFormats = ref<FormatInfo[]>([])
const generateFormats = ref<FormatInfo[]>([])
const filesRetention = ref(30)
const documentsRetention = ref(7)

const docTitle = ref('')
const docFormat = ref('md')
const docContent = ref('')
const generating = ref(false)
const generateError = ref('')

const formatOptions = computed<FormatInfo[]>(() =>
  generateFormats.value.length ? generateFormats.value : DEFAULT_FORMATS,
)
const selectedFormat = computed(
  () => formatOptions.value.find((item) => item.format === docFormat.value) ?? null,
)
const selectedReason = computed(() => {
  const option = selectedFormat.value
  if (!option || option.available) return ''
  return option.reason || '该格式当前不可用'
})
const canGenerate = computed(
  () =>
    !generating.value &&
    docTitle.value.trim() !== '' &&
    docContent.value.trim() !== '' &&
    selectedFormat.value?.available === true,
)
const degraded = computed(() => {
  const seen = new Set<string>()
  const items: FormatInfo[] = []
  for (const item of [...readFormats.value, ...generateFormats.value]) {
    if (item.available) continue
    const key = `${item.format}|${item.reason ?? ''}`
    if (seen.has(key)) continue
    seen.add(key)
    items.push(item)
  }
  return items
})
const contentHint = computed(() => {
  switch (docFormat.value) {
    case 'csv':
      return '每行一条记录，逗号分隔；支持引号转义。'
    case 'pptx':
      return '使用单独一行 --- 分隔幻灯片；空行也会分组。'
    case 'html':
      return '内容会进行 HTML 转义，不会执行脚本或嵌入宏。'
    case 'docx':
      return '每个非空行生成一个段落。'
    case 'xlsx':
      return '按 CSV 行列写入第一个工作表；公式按文本保存。'
    default:
      return '按纯文本保存；Markdown 会以标题作为一级标题。'
  }
})

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function cleanText(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function cleanNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function parseFormat(value: unknown): FormatInfo | null {
  if (!isRecord(value)) return null
  const format = cleanText(value.format)
  if (!format) return null
  return {
    format,
    label: cleanText(value.label, format),
    available: value.available !== false,
    reason: typeof value.reason === 'string' ? value.reason : null,
  }
}

function parseFormats(value: unknown): FormatInfo[] {
  if (!Array.isArray(value)) return []
  return value.map(parseFormat).filter((item): item is FormatInfo => item !== null)
}

function parseFile(value: unknown): FileItem | null {
  if (!isRecord(value)) return null
  const id = cleanText(value.id)
  if (!id) return null
  return {
    id,
    name: cleanText(value.name, id),
    kind: cleanText(value.kind, 'text'),
    size: cleanNumber(value.size),
    created_at: cleanText(value.created_at),
    download_url: cleanText(value.download_url, `/api/files/${encodeURIComponent(id)}`),
    previewable: value.previewable !== false,
  }
}

function parseDocument(value: unknown): DocumentItem | null {
  if (!isRecord(value)) return null
  const id = cleanText(value.id)
  if (!id) return null
  return {
    id,
    name: cleanText(value.name, id),
    kind: cleanText(value.kind, 'text'),
    size: cleanNumber(value.size),
    created_at: cleanText(value.created_at),
    download_url: cleanText(value.download_url, `/api/documents/${encodeURIComponent(id)}`),
  }
}

function parseList<T>(value: unknown, parser: (item: unknown) => T | null): T[] {
  if (!Array.isArray(value)) return []
  return value.map(parser).filter((item): item is T => item !== null)
}

function errorText(exc: unknown, fallback: string): string {
  if (exc instanceof ApiError) return exc.message || fallback
  if (exc instanceof Error && exc.message) return exc.message
  return fallback
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind
}

function formatBytes(value: number): string {
  if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${value} B`
}

function formatDate(value: string): string {
  if (!value) return '时间未知'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const [filesResponse, documentsResponse] = await Promise.all([
      api.get<FilesResponse>('/api/files'),
      api.get<DocumentsResponse>('/api/documents'),
    ])
    files.value = parseList(filesResponse.files, parseFile)
    readFormats.value = parseFormats(filesResponse.formats?.read)
    if (!readFormats.value.length) readFormats.value = parseFormats(filesResponse.formats?.generate)
    documents.value = parseList(documentsResponse.documents, parseDocument)
    generateFormats.value = parseFormats(documentsResponse.formats)
    if (!generateFormats.value.length) {
      generateFormats.value = parseFormats(filesResponse.formats?.generate)
    }
    filesRetention.value = cleanNumber(filesResponse.retention_days, 30)
    documentsRetention.value = cleanNumber(documentsResponse.retention_days, 7)
  } catch (exc) {
    loadError.value = errorText(exc, '加载文件列表失败')
  } finally {
    loading.value = false
  }
}

async function responseDetail(response: Response): Promise<string> {
  const raw = await response.text()
  if (!raw) return ''
  try {
    const data: unknown = JSON.parse(raw)
    if (isRecord(data)) return cleanText(data.detail)
  } catch {
    return ''
  }
  return ''
}

async function uploadFiles(picked: File[]): Promise<void> {
  if (!picked.length || uploading.value) return
  uploading.value = true
  uploadMessage.value = `正在上传 ${picked.length} 个文件…`
  let uploaded = 0
  let firstError = ''
  try {
    for (const file of picked) {
      try {
        const response = await fetch(`/api/files?name=${encodeURIComponent(file.name)}`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'Content-Type': file.type || 'application/octet-stream',
            'X-CSRF-Token': session.csrf,
          },
          body: file,
        })
        if (!response.ok) {
          const detail = await responseDetail(response)
          throw new Error(
            response.status === 401
              ? '登录已过期，请重新登录'
              : detail || `${file.name} 上传失败（${response.status}）`,
          )
        }
        uploaded += 1
      } catch (exc) {
        firstError ||= errorText(exc, `${file.name} 上传失败`)
      }
    }
    if (uploaded) {
      uploadMessage.value = `已上传 ${uploaded} 个文件`
      toast.push(`已上传 ${uploaded} 个文件`, 'success')
      await load()
    }
    if (firstError) {
      uploadMessage.value = `有文件上传失败：${firstError}`
      toast.push(uploadMessage.value, 'error')
    }
  } finally {
    uploading.value = false
  }
}

function onReject(message: string): void {
  toast.push(message, 'error')
}

async function togglePreview(item: FileItem): Promise<void> {
  if (preview.value?.id === item.id) {
    preview.value = null
    return
  }
  previewBusy.value = item.id
  try {
    const data = await api.get<PreviewResponse>(
      `/api/files/${encodeURIComponent(item.id)}/preview`,
    )
    preview.value = {
      id: item.id,
      name: item.name,
      text: cleanText(data.text),
      truncated: data.truncated === true,
    }
  } catch (exc) {
    toast.push(errorText(exc, '读取文件内容失败'), 'error')
  } finally {
    previewBusy.value = ''
  }
}

async function removeFile(item: FileItem): Promise<void> {
  const confirmed = await ask({
    title: '删除文件',
    message: `确定删除「${item.name}」？删除后需要重新上传。`,
    confirmText: '删除',
    danger: true,
  })
  if (!confirmed) return
  deleting.value = item.id
  try {
    await api.post(`/api/files/${encodeURIComponent(item.id)}/delete`)
    if (preview.value?.id === item.id) preview.value = null
    toast.push('文件已删除', 'success')
    await load()
  } catch (exc) {
    toast.push(errorText(exc, '删除文件失败'), 'error')
  } finally {
    deleting.value = ''
  }
}

async function generateDocument(): Promise<void> {
  generateError.value = ''
  if (!selectedFormat.value?.available) {
    generateError.value = selectedReason.value || '该格式当前不可用'
    return
  }
  if (!docTitle.value.trim()) {
    generateError.value = '请填写标题'
    return
  }
  if (!docContent.value.trim()) {
    generateError.value = '请填写内容'
    return
  }
  generating.value = true
  try {
    await api.post('/api/documents', {
      title: docTitle.value.trim(),
      format: docFormat.value,
      content: docContent.value,
    })
    toast.push('文档已生成', 'success')
    docContent.value = ''
    await load()
  } catch (exc) {
    generateError.value = errorText(exc, '文档生成失败')
  } finally {
    generating.value = false
  }
}

async function removeDocument(item: DocumentItem): Promise<void> {
  const confirmed = await ask({
    title: '删除文档',
    message: `确定删除「${item.name}」？下载链接会立即失效。`,
    confirmText: '删除',
    danger: true,
  })
  if (!confirmed) return
  deleting.value = item.id
  try {
    await api.post(`/api/documents/${encodeURIComponent(item.id)}/delete`)
    toast.push('文档已删除', 'success')
    await load()
  } catch (exc) {
    toast.push(errorText(exc, '删除文档失败'), 'error')
  } finally {
    deleting.value = ''
  }
}

onMounted(async () => {
  await load()
})
</script>

<template>
  <section class="files-page" data-test="files-page">
    <p v-if="loadError" class="notice error" role="alert" data-test="files-error">
      {{ loadError }}
      <AppButton size="sm" :disabled="loading" @click="load">重试</AppButton>
    </p>

    <div v-if="degraded.length" class="notice" role="status" data-test="formats-notice">
      <strong>部分格式不可用：</strong>
      <span v-for="item in degraded" :key="`${item.format}-${item.reason}`" class="degraded-item">
        {{ item.label }}：{{ item.reason || '依赖未安装' }}
      </span>
    </div>

    <SectionCard
      title="文件读取"
      description="只读取通过此页面上传并由服务器命名的文件；不会接受任意路径。"
      icon="▤"
    >
      <template #actions>
        <AppButton size="sm" :disabled="loading || uploading" @click="load">刷新</AppButton>
      </template>

      <Dropzone
        :accept="ACCEPT"
        :max-size="MAX_FILE"
        multiple
        label="拖入或点击选择要读取的文件"
        data-test="files-dropzone"
        @files="uploadFiles"
        @reject="onReject"
      />
      <p class="hint">
        支持 TXT、MD、HTML、CSV、DOCX、PPTX、XLSX；单文件不超过
        {{ Math.round(MAX_FILE / 1024 / 1024) }} MB，保留 {{ filesRetention }} 天。
        上传的 HTML 始终按纯文本处理。
      </p>
      <p v-if="uploading || uploadMessage" class="hint" role="status" aria-live="polite">
        {{ uploadMessage }}
      </p>

      <p v-if="loading" class="hint">加载中…</p>
      <p v-else-if="!files.length" class="hint" data-test="files-empty">
        还没有上传文件。选择文件后可以预览文本或下载。
      </p>
      <ul v-else class="item-list" data-test="files-list">
        <li v-for="item in files" :key="item.id" class="item" data-test="files-item">
          <div class="item-main">
            <strong>{{ item.name }}</strong>
            <p class="hint">
              {{ kindLabel(item.kind) }} · {{ formatBytes(item.size) }} ·
              {{ formatDate(item.created_at) }}
            </p>
          </div>
          <div class="item-actions">
            <AppButton
              size="sm"
              :disabled="previewBusy === item.id || !item.previewable"
              :aria-pressed="preview?.id === item.id"
              @click="togglePreview(item)"
            >
              {{ preview?.id === item.id ? '收起' : previewBusy === item.id ? '读取中…' : '预览' }}
            </AppButton>
            <a class="btn sm" :href="item.download_url" data-test="file-download">下载</a>
            <AppButton
              size="sm"
              variant="danger"
              :disabled="deleting === item.id"
              @click="removeFile(item)"
            >
              删除
            </AppButton>
          </div>
        </li>
      </ul>

      <div v-if="preview" class="preview" data-test="file-preview-box">
        <div class="preview-head">
          <strong>{{ preview.name }}</strong>
          <span v-if="preview.truncated" class="hint">内容过长，已截断</span>
          <AppButton size="sm" @click="preview = null">关闭预览</AppButton>
        </div>
        <pre data-test="file-preview">{{ preview.text }}</pre>
      </div>
    </SectionCard>

    <SectionCard
      title="文档生成"
      description="文件写入固定的导出目录，文件名由服务器生成；HTML 会转义，不执行宏或脚本。"
      icon="✎"
    >
      <form class="document-form" data-test="documents-form" @submit.prevent="generateDocument">
        <AppField id="document-title" label="标题" hint="最多 80 个字符，用于文档标题与下载文件名。">
          <input
            id="document-title"
            v-model="docTitle"
            type="text"
            maxlength="80"
            required
            data-test="document-title"
          />
        </AppField>

        <fieldset class="format-grid" data-test="document-format">
          <legend>输出格式</legend>
          <label
            v-for="option in formatOptions"
            :key="option.format"
            class="format-option"
            :class="{ disabled: !option.available }"
            :data-test="`document-format-${option.format}`"
          >
            <input
              v-model="docFormat"
              type="radio"
              name="document-format"
              :value="option.format"
              :disabled="!option.available"
            />
            <span>{{ option.label }}</span>
            <small v-if="!option.available">{{ option.reason || '不可用' }}</small>
          </label>
        </fieldset>

        <AppField id="document-content" label="内容" :hint="contentHint">
          <textarea
            id="document-content"
            v-model="docContent"
            rows="9"
            maxlength="200000"
            required
            data-test="document-content"
          />
        </AppField>

        <p v-if="generateError" class="notice error" role="alert" data-test="document-error">
          {{ generateError }}
        </p>
        <p v-else-if="selectedReason" class="notice" data-test="document-unavailable">
          {{ selectedReason }}
        </p>

        <div class="form-actions">
          <AppButton type="submit" variant="primary" :disabled="!canGenerate">
            {{ generating ? '生成中…' : '生成文档' }}
          </AppButton>
          <span class="hint">生成后保留 {{ documentsRetention }} 天，过期自动清理。</span>
        </div>
      </form>

      <p v-if="loading" class="hint">加载中…</p>
      <p v-else-if="!documents.length" class="hint" data-test="documents-empty">
        还没有生成文档。
      </p>
      <ul v-else class="item-list" data-test="documents-list">
        <li v-for="item in documents" :key="item.id" class="item" data-test="documents-item">
          <div class="item-main">
            <strong>{{ item.name }}</strong>
            <p class="hint">
              {{ kindLabel(item.kind) }} · {{ formatBytes(item.size) }} ·
              {{ formatDate(item.created_at) }}
            </p>
          </div>
          <div class="item-actions">
            <a class="btn sm" :href="item.download_url" data-test="document-download">下载</a>
            <AppButton
              size="sm"
              variant="danger"
              :disabled="deleting === item.id"
              @click="removeDocument(item)"
            >
              删除
            </AppButton>
          </div>
        </li>
      </ul>
    </SectionCard>
  </section>
</template>

<style scoped>
.files-page {
  display: grid;
  gap: var(--gap-grid);
}
.hint {
  color: var(--text-8);
  font-size: var(--fs-12);
  margin: 8px 0 0;
}
.degraded-item {
  display: block;
  margin-top: 4px;
}
.item-list {
  display: grid;
  gap: 8px;
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
}
.item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.item-main {
  min-width: 0;
}
.item-main strong {
  display: block;
  overflow-wrap: anywhere;
}
.item-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.document-form {
  display: grid;
  gap: 14px;
}
.format-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 8px;
  margin: 0;
  padding: 0;
  border: 0;
}
.format-grid legend {
  margin-bottom: 6px;
  color: var(--text-5);
  font-size: var(--fs-13);
}
.format-option {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
  cursor: pointer;
}
.format-option.disabled {
  cursor: not-allowed;
  opacity: 0.65;
}
.format-option small {
  color: var(--danger);
  font-size: var(--fs-12);
}
.preview {
  margin-top: 14px;
  padding: 12px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.preview pre {
  max-height: 320px;
  overflow: auto;
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: var(--fs-12);
}
@media (max-width: 700px) {
  .item {
    align-items: flex-start;
    flex-direction: column;
  }
  .item-actions {
    justify-content: flex-start;
  }
}
</style>
