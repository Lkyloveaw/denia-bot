<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import type { BotNameResponse } from '../../api/types'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import SectionCard from '../../components/ui/SectionCard.vue'

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()
const name = ref('')
const source = ref('')
const saved = ref('')
const busy = ref(false)

async function load() {
  try {
    const data = await api.get<BotNameResponse>('/api/bot-name')
    name.value = data.name
    source.value = data.source
    saved.value = data.name
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '无法读取 Bot 名称', 'error')
  }
}

async function save() {
  busy.value = true
  try {
    const data = await api.post<BotNameResponse>('/api/bot-name', { name: name.value.trim() })
    name.value = data.name
    source.value = data.source
    saved.value = data.name
    toast.push('Bot 名称已保存', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

async function reset() {
  const ok = await ask({
    title: '恢复默认名称',
    message: '将名称恢复为「达妮娅」，并删除面板设置文件。继续？',
    confirmText: '恢复默认',
    danger: true,
  })
  if (!ok) return
  busy.value = true
  try {
    const data = await api.post<BotNameResponse>('/api/bot-name', { reset: true })
    name.value = data.name
    source.value = data.source
    saved.value = data.name
    toast.push('已恢复默认名称', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '恢复失败', 'error')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <SectionCard title="Bot 基本信息" description="设置机器人显示名称；保存后立即生效。" icon="◈">
    <div class="form-grid">
      <label class="field">
        <span>机器人名称</span>
        <input v-model="name" maxlength="40" placeholder="如：达妮娅" />
        <small>当前来源：{{ source || '—' }}</small>
      </label>
    </div>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy || !name.trim()" @click="save">
        保存名称
      </button>
      <button type="button" class="btn" :disabled="busy" @click="reset">恢复默认</button>
      <span class="hint">{{ saved ? `已保存：${saved}` : '' }}</span>
    </div>
  </SectionCard>
</template>
