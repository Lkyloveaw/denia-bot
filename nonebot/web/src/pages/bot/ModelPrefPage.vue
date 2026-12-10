<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useToast } from '../../composables/useToast'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'

type ModelView = {
  provider: { base_url: string; key_configured: boolean; model_name?: string }
  state: { primary_model?: string | null; secondary_model?: string | null }
  active_model?: string
  revision?: string
  publication?: { published?: boolean; reason?: string }
}

const api = useApi()
const toast = useToast()
const view = ref<ModelView | null>(null)
const baseUrl = ref('')
const apiKey = ref('')
const primary = ref('')
const secondary = ref('')
const models = ref<string[]>([])
const busy = ref(false)

const primaryOptions = computed(() => models.value.map((name) => ({ value: name, label: name })))
const secondaryOptions = computed(() => [
  { value: '', label: '不设置次选' },
  ...models.value.map((name) => ({ value: name, label: name })),
])

async function load() {
  try {
    const data = await api.get<ModelView>('/api/model-pref')
    view.value = data
    baseUrl.value = data.provider.base_url
    primary.value = data.state.primary_model || data.active_model || ''
    secondary.value = data.state.secondary_model || ''
    if (primary.value) models.value = [primary.value]
    if (secondary.value && !models.value.includes(secondary.value)) models.value.push(secondary.value)
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '无法读取模型设置', 'error')
  }
}

async function fetchModels() {
  busy.value = true
  try {
    const data = await api.post<{ models: string[] }>('/api/model-pref/upstream', {
      base_url: baseUrl.value,
      ...(apiKey.value ? { api_key: apiKey.value } : {}),
    })
    models.value = data.models
    if (!primary.value && data.models.length) primary.value = data.models[0]
    toast.push(`已获取 ${data.models.length} 个模型`, 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '获取模型列表失败', 'error')
  } finally {
    busy.value = false
  }
}

async function saveModels() {
  busy.value = true
  try {
    await api.post('/api/model-pref', { primary: primary.value, secondary: secondary.value })
    await load()
    toast.push('模型设置已保存，下一条回复生效', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

async function saveProvider() {
  busy.value = true
  try {
    await api.post('/api/model-pref/provider', {
      base_url: baseUrl.value,
      ...(apiKey.value ? { api_key: apiKey.value } : {}),
    })
    apiKey.value = ''
    await load()
    toast.push('提供商已保存，重启机器人后生效', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <SectionCard title="模型设置" description="维护默认提供商的 base URL 与只写 Key，以及首选/次选模型。" icon="⚙">
    <div v-if="view && view.publication && !view.publication.published" class="notice error">
      模型配置尚未发布：{{ view.publication.reason }}
    </div>
    <div class="form-grid">
      <label class="field">
        <span>Base URL</span>
        <input v-model="baseUrl" placeholder="http://127.0.0.1:8090/v1" autocomplete="off" />
        <small>OpenAI 兼容地址，通常以 /v1 结尾；不要填查询参数或账号密码。</small>
      </label>
      <label class="field">
        <span>API Key</span>
        <input
          v-model="apiKey"
          type="password"
          autocomplete="new-password"
          :placeholder="view?.provider.key_configured ? '已配置；留空保持现有 Key' : '尚未配置'"
        />
        <small>只写不读；Key 只发给上面的提供商地址。</small>
      </label>
    </div>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy" @click="saveProvider">保存提供商</button>
      <button type="button" class="btn" :disabled="busy" @click="fetchModels">获取模型列表</button>
      <span class="hint">提供商保存后需要重启机器人。</span>
    </div>

    <div class="form-grid" style="margin-top: 20px">
      <div class="field">
        <span>首选模型</span>
        <Listbox v-model="primary" :options="primaryOptions" label="首选模型" />
        <small>当前生效：{{ view?.active_model || '—' }}</small>
      </div>
      <div class="field">
        <span>次选模型</span>
        <Listbox v-model="secondary" :options="secondaryOptions" label="次选模型" />
        <small>首选这一回合没产出时降级到次选。</small>
      </div>
    </div>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy || !primary" @click="saveModels">
        保存模型设置
      </button>
      <button type="button" class="btn" :disabled="busy" @click="load">刷新</button>
    </div>
  </SectionCard>
</template>
