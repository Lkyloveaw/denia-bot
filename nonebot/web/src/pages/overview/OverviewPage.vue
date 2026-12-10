<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import type { OverviewResponse } from '../../api/types'
import StatusDot from '../../components/ui/StatusDot.vue'

const api = useApi()
const data = ref<OverviewResponse | null>(null)
const error = ref('')
const loading = ref(false)
const stale = ref(false)
const lastUpdated = ref<number | null>(null)
let timer: number | undefined

function number(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : value.toLocaleString('zh-CN')
}

function uptime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours > 0 ? `${hours} 小时 ${minutes} 分` : `${minutes} 分`
}

async function load() {
  if (loading.value) return
  loading.value = true
  try {
    data.value = await api.get<OverviewResponse>('/api/overview?days=1')
    error.value = ''
    stale.value = false
    lastUpdated.value = Date.now()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '概览暂不可用'
    stale.value = data.value !== null
  } finally {
    loading.value = false
  }
}

const connected = computed(() => data.value?.bot.connected)
const connectionTone = computed(() =>
  connected.value === true ? 'good' : connected.value === false ? 'bad' : 'unknown',
)
const connectionLabel = computed(() =>
  connected.value === true ? '已连接' : connected.value === false ? '未连接' : '连接未知',
)
const updatedLabel = computed(() => {
  if (lastUpdated.value === null) return ''
  return new Date(lastUpdated.value).toLocaleTimeString('zh-CN', { hour12: false })
})

onMounted(() => {
  void load()
  timer = window.setInterval(() => {
    if (!document.hidden) void load()
  }, 10000)
})
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div class="overview-page">
    <div v-if="error" class="notice error" role="alert">
      {{ error }}
      <span v-if="stale && updatedLabel"> · 显示上次数据（{{ updatedLabel }}）</span>
      <button v-if="!data" type="button" class="btn sm" @click="load">重试</button>
    </div>

    <section class="hero" aria-labelledby="hero-title">
      <div class="hero-main">
        <div>
          <div class="hero-bot">
            <span class="avatar" aria-hidden="true">达</span>
            <strong>达妮娅 · OneBot</strong>
            <span class="pill">
              <StatusDot :tone="connectionTone" />
              {{ connectionLabel }}
            </span>
          </div>
          <h2 id="hero-title" class="hero-sub">
            {{ data?.bot.ok ? '机器人服务正在运行。' : '机器人状态暂不可用。' }}
          </h2>
          <p class="page-desc">
            运行时长 {{ uptime(data?.bot.uptime) }} · 版本 {{ data?.bot.version || '—' }}
          </p>
        </div>
        <button type="button" class="btn" :disabled="loading" @click="load">
          {{ loading ? '刷新中…' : '刷新概览' }}
        </button>
      </div>
      <div class="kpis" aria-label="今日概览">
        <div class="kpi"><span>今日消息</span><b>{{ number(data?.today.messages) }}</b><small>接收</small></div>
        <div class="kpi"><span>今日回复</span><b>{{ number(data?.today.replies) }}</b><small>模型回复</small></div>
        <div class="kpi"><span>今日 Token</span><b>{{ number(data?.today.tokens) }}</b><small>模型用量</small></div>
        <div class="kpi"><span>待处理任务</span><b>{{ number(data?.today.tasks_pending) }}</b><small>助手队列</small></div>
        <div class="kpi"><span>订阅到期</span><b>{{ number(data?.today.subscriptions_due) }}</b><small>近期提醒</small></div>
        <div class="kpi"><span>告警</span><b>{{ number(data?.today.alerts) }}</b><small>最近 24 小时</small></div>
      </div>
    </section>

    <section class="card zone" data-test="bot-today">
      <div class="zone-head"><h2>Bot 今日</h2><span class="text-hint">每 10 秒刷新</span></div>
      <div v-if="!data?.today.ok" class="notice">Bot 今日暂不可用：{{ data?.today.error || '数据源未就绪' }}</div>
      <div v-else class="zone-grid">
        <div class="metric"><span>连接</span><strong>{{ connectionLabel }}</strong></div>
        <div class="metric"><span>运行时长</span><strong>{{ uptime(data.bot.uptime) }}</strong></div>
        <div class="metric"><span>今日消息</span><strong>{{ number(data.today.messages) }}</strong></div>
        <div class="metric"><span>今日回复</span><strong>{{ number(data.today.replies) }}</strong></div>
      </div>
      <div class="card-head" style="margin-top: 18px">
        <h2>最近动作</h2>
      </div>
      <ul v-if="data?.recent?.length" class="list-reset recent-list">
        <li v-for="item in data.recent" :key="`${item.at}-${item.title}`" class="recent-item">
          <span>{{ item.title }} <span class="muted">{{ item.detail }}</span></span>
          <a v-if="item.href" :href="item.href">查看</a>
        </li>
      </ul>
      <div v-else class="empty">暂无最近动作</div>
    </section>

    <section class="card zone" data-test="server-monitor">
      <div class="zone-head"><h2>服务器监控</h2><span class="text-hint">采样与历史趋势</span></div>
      <div v-if="!data?.server.ok" class="notice">
        服务器监控暂不可用：{{ data?.server.error === 'status_disabled' ? '状态采样已关闭' : '数据源未就绪' }}
      </div>
      <div v-else class="zone-grid">
        <div class="metric"><span>CPU</span><strong>{{ data.server.cpu ?? '—' }}%</strong></div>
        <div class="metric"><span>内存</span><strong>{{ data.server.memory ?? '—' }}%</strong></div>
        <div class="metric"><span>磁盘</span><strong>{{ data.server.disk ?? '—' }}%</strong></div>
        <div class="metric"><span>负载</span><strong>{{ data.server.load || '—' }}</strong></div>
        <div class="metric"><span>温度</span><strong>{{ data.server.temp ?? '—' }}°C</strong></div>
        <div class="metric"><span>运行时长</span><strong>{{ uptime(data.server.uptime) }}</strong></div>
      </div>
    </section>
  </div>
</template>
