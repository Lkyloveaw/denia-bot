<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import type { MetaResponse } from '../../api/types'
import SectionCard from '../../components/ui/SectionCard.vue'

const api = useApi()
const meta = ref<MetaResponse | null>(null)
const tab = ref<'image' | 'tts'>('image')

onMounted(async () => {
  try {
    meta.value = await api.get<MetaResponse>('/api/meta')
  } catch {
    meta.value = null
  }
})

function enabled(kind: 'image' | 'tts'): boolean {
  if (!meta.value) return false
  return kind === 'image' ? Boolean(meta.value.features.image_gen) : Boolean(meta.value.features.tts)
}
</script>

<template>
  <SectionCard title="生成" description="生图与语音入口；后端模型未装配时保持禁用。" icon="✧">
    <div class="tabs" role="tablist" aria-label="生成类型">
      <button
        type="button"
        class="tab"
        role="tab"
        :aria-selected="tab === 'image'"
        @click="tab = 'image'"
      >
        图片
      </button>
      <button
        type="button"
        class="tab"
        role="tab"
        :aria-selected="tab === 'tts'"
        @click="tab = 'tts'"
      >
        语音
      </button>
    </div>
    <div v-if="tab === 'image'">
      <p class="text-hint">配置生图 provider 后可排队出图；T1 只保留入口。</p>
      <button type="button" class="btn primary" data-test="generate-image" :disabled="!enabled('image')">
        生成图片
      </button>
      <p v-if="!enabled('image')" class="notice" style="margin-top: 12px">后端模型未装配</p>
    </div>
    <div v-else>
      <p class="text-hint">配置 TTS provider 后可把文本转为语音；不做声音克隆。</p>
      <button type="button" class="btn primary" data-test="generate-tts" :disabled="!enabled('tts')">
        生成语音
      </button>
      <p v-if="!enabled('tts')" class="notice" style="margin-top: 12px">后端模型未装配</p>
    </div>
    <p class="text-hint" style="margin-top: 18px">
      需要管理插件参数？<router-link :to="{ name: 'tools.plugins' }">打开插件管理</router-link>
    </p>
    <p class="text-hint" style="margin-top: 8px">
      管理上传文件与导出文档？<router-link :to="{ name: 'tools.files' }">打开文件与文档</router-link>
      · 检索已抓取内容？<router-link :to="{ name: 'tools.search' }">打开搜索</router-link>
    </p>
    <p class="text-hint" style="margin-top: 8px">
      管理定时提醒？<router-link :to="{ name: 'tools.reminders' }">打开提醒</router-link>
      · 维护课表与日程？<router-link :to="{ name: 'tools.schedule' }">打开课表</router-link>
      · 配置每日简报？<router-link :to="{ name: 'tools.briefings' }">打开简报</router-link>
    </p>
  </SectionCard>
</template>
