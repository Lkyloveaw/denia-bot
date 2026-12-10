<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import type { TokenSummary } from '../../api/types'
import SectionCard from '../../components/ui/SectionCard.vue'

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()
const days = ref(7)
const data = ref<TokenSummary | null>(null)
const busy = ref(false)
const loadError = ref('')

function number(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : value.toLocaleString('zh-CN')
}

async function load() {
  busy.value = true
  try {
    data.value = await api.get<TokenSummary>(`/api/token?days=${days.value}`)
    loadError.value = ''
  } catch (exc) {
    loadError.value = exc instanceof Error ? exc.message : '无法读取 Token 统计'
    toast.push(loadError.value, 'error')
  } finally {
    busy.value = false
  }
}

async function clear() {
  const ok = await ask({
    title: '清空 Token 统计',
    message: '清空全部 token 统计？此操作不可撤销。',
    confirmText: '清空',
    danger: true,
  })
  if (!ok) return
  try {
    await api.post('/api/token/clear', {})
    await load()
    toast.push('已清空 Token 统计', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '清空失败', 'error')
  }
}

function setDays(value: number) {
  days.value = value
  void load()
}

onMounted(load)
</script>

<template>
  <SectionCard title="Token 消耗" description="按天累计的模型用量与模型排名。" icon="◫">
    <div v-if="loadError" class="notice error" role="alert">{{ loadError }}</div>
    <div class="tabs" role="tablist" aria-label="统计区间">
      <button
        v-for="value in [1, 7, 30, 90]"
        :key="value"
        type="button"
        class="tab"
        role="tab"
        :aria-selected="days === value"
        @click="setDays(value)"
      >
        {{ value === 1 ? '今天' : `近 ${value} 天` }}
      </button>
    </div>
    <div class="kpis">
      <div class="kpi"><span>今日</span><b>{{ number(data?.totals.today) }}</b><small>tokens</small></div>
      <div class="kpi"><span>本周</span><b>{{ number(data?.totals.week) }}</b><small>tokens</small></div>
      <div class="kpi"><span>本月</span><b>{{ number(data?.totals.month) }}</b><small>tokens</small></div>
      <div class="kpi"><span>累计</span><b>{{ number(data?.totals.all) }}</b><small>tokens</small></div>
    </div>
    <div class="card-head" style="margin-top: 20px"><h2>模型排名</h2></div>
    <div class="table-wrap">
      <table>
        <thead><tr><th>模型</th><th>tokens</th><th>调用</th><th>占比</th></tr></thead>
        <tbody>
          <tr v-for="model in data?.models ?? []" :key="model.model">
            <td>{{ model.model }}</td>
            <td>{{ model.tokens.toLocaleString() }}</td>
            <td>{{ model.calls }}</td>
            <td>{{ (model.share * 100).toFixed(1) }}%</td>
          </tr>
          <tr v-if="!data?.models?.length"><td colspan="4"><div class="empty">暂无统计</div></td></tr>
        </tbody>
      </table>
    </div>
    <div class="form-actions">
      <button type="button" class="btn" :disabled="busy" @click="load">刷新</button>
      <button type="button" class="btn danger" :disabled="busy" @click="clear">清空统计</button>
    </div>
  </SectionCard>
</template>
