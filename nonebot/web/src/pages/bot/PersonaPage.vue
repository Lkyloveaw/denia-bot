<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'

type PersonaView = {
  templates: Array<{ name: string }>
  content: string
  active_model?: string
  resolved?: { template?: string; exists?: boolean }
  current?: { exists?: boolean }
  publication?: { published?: boolean; reason?: string }
}

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()
const view = ref<PersonaView | null>(null)
const content = ref('')
const preset = ref('')
const busy = ref(false)

const options = computed(() =>
  (view.value?.templates ?? []).map((item) => ({ value: item.name, label: item.name })),
)
const dirty = computed(() => Boolean(view.value) && content.value !== (view.value?.content ?? ''))

async function load() {
  try {
    const data = await api.get<PersonaView>('/api/persona/current')
    view.value = data
    content.value = data.content ?? ''
    preset.value = ''
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '无法读取人格模板', 'error')
  }
}

async function loadPreset() {
  if (!preset.value) return
  if (dirty.value) {
    const ok = await ask({
      title: '覆盖当前人格正文',
      message: '加载预设会覆盖 current.jinja2 中尚未保存的编辑。继续？',
      confirmText: '覆盖并加载',
      danger: true,
    })
    if (!ok) return
  }
  busy.value = true
  try {
    await api.post('/api/persona', { preset: preset.value, scope: 'active' })
    await load()
    toast.push('预设已加载', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '加载预设失败', 'error')
  } finally {
    busy.value = false
  }
}

async function saveBody() {
  busy.value = true
  try {
    await api.post('/api/persona/current', { content: content.value })
    await load()
    toast.push('人格正文已保存，下一条回复生效', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <SectionCard title="人格模板" description="从预设加载，或直接编辑 current.jinja2；保存前会校验 Jinja2 语法。" icon="◈">
    <div v-if="view && view.publication && !view.publication.published" class="notice error">
      模型配置尚未发布：{{ view.publication.reason }}
    </div>
    <div class="form-grid">
      <div class="field">
        <span>预设模板</span>
        <Listbox v-model="preset" :options="options" label="预设模板" />
        <small>当前生效：{{ view?.resolved?.template || '—' }}；模型：{{ view?.active_model || '—' }}</small>
      </div>
      <div class="field">
        <span>操作</span>
        <button type="button" class="btn" :disabled="busy || !preset" @click="loadPreset">
          加载预设到 current.jinja2
        </button>
      </div>
    </div>
    <label class="field" style="margin-top: 16px">
      <span>current.jinja2 正文</span>
      <textarea
        v-model="content"
        rows="18"
        spellcheck="false"
        wrap="off"
        placeholder="尚未创建：请先在上方加载预设。"
        style="min-height: 280px; font-family: var(--font-mono); white-space: pre; overflow: auto"
      />
      <small>空内容、NUL、UTF-8、128 KiB 上限和 Jinja2 语法由后端校验；失败保留原文件。</small>
    </label>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy" @click="saveBody">保存当前人格</button>
      <button type="button" class="btn" :disabled="busy" @click="load">刷新</button>
      <span class="hint">{{ dirty ? '有未保存修改' : '已同步' }}</span>
    </div>
  </SectionCard>
</template>
