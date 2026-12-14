<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import type { OverviewResponse } from '../../api/types'
import Drawer from '../../components/ui/Drawer.vue'
import StatusDot from '../../components/ui/StatusDot.vue'

type Zone = 'today' | 'server'

const ERROR_LABELS: Record<string, string> = {
  db_unavailable: '消息数据库不可用',
  token_unavailable: 'Token 账本不可用',
  tasks_unavailable: '助手任务库不可用',
  subscriptions_unavailable: '订阅数据不可用',
  subscriptions_partial: '部分订阅源不可用',
  alerts_unavailable: '告警库不可用',
  monitor_unavailable: 'Bot 监控不可用',
  status_disabled: '状态采样已关闭',
}
const ERROR_DETAILS: Record<string, string> = {
  db_unavailable:
    'MuiceBot 消息库缺失、不可读或表结构不匹配，今日消息与回复保持为 —，不会用 0 或历史数据填充。',
  token_unavailable:
    'Token 账本缺失或损坏，Token 用量保持为 —；消息、回复与服务器监控不受影响。',
  tasks_unavailable:
    '助手任务库缺失或损坏，待处理与运行中任务保持为 —，其他统计不受影响。',
  subscriptions_unavailable:
    '订阅数据源全部读取失败，订阅到期数保持为 —，不会用 0 填充。',
  subscriptions_partial:
    '部分订阅源读取失败，订阅到期数只统计可读取的来源。',
  alerts_unavailable:
    '状态卡告警库缺失或损坏，近 24 小时告警数保持为 —，不会用 0 填充。',
  monitor_unavailable:
    '无法读取 Bot 进程状态，连接与运行时长显示为未知；今日统计与服务器监控不受影响。',
  status_disabled:
    '服务器状态采样已关闭，CPU、内存、磁盘等指标保持为 —，不会伪造曲线或历史缓存。',
}

const api = useApi()
const data = ref<OverviewResponse | null>(null)
const error = ref('')
const loading = ref(false)
const stale = ref(false)
const lastUpdated = ref<number | null>(null)
const detailsOpen = ref(false)
const detailsZone = ref<Zone>('today')
let timer: number | undefined
let controller: AbortController | null = null

function number(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : value.toLocaleString('zh-CN')
}

function uptime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours > 0 ? `${hours} 小时 ${minutes} 分` : `${minutes} 分`
}

function errorLabel(code: string | null | undefined): string {
  return code ? ERROR_LABELS[code] ?? code : '数据源未就绪'
}

function cancel() {
  controller?.abort()
  controller = null
  loading.value = false
}

async function load() {
  if (loading.value) return
  const current = new AbortController()
  controller = current
  loading.value = true
  try {
    const next = await api.get<OverviewResponse>('/api/overview?days=1', current.signal)
    if (current.signal.aborted) return
    data.value = next
    error.value = ''
    stale.value = false
    lastUpdated.value = Date.now()
  } catch (exc) {
    if (current.signal.aborted) return
    error.value = exc instanceof Error ? exc.message : '概览暂不可用'
    stale.value = data.value !== null
  } finally {
    if (controller === current) {
      controller = null
      loading.value = false
    }
  }
}

function onVisibilityChange() {
  if (document.hidden) cancel()
  else void load()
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
const detailsTitle = computed(() =>
  detailsZone.value === 'today' ? 'Bot 今日暂不可用' : '服务器监控暂不可用',
)
const detailsCode = computed(() => {
  if (!data.value) return 'unavailable'
  return detailsZone.value === 'today'
    ? data.value.today.error ?? 'unavailable'
    : data.value.server.error ?? 'unavailable'
})
const detailsMessage = computed(
  () => ERROR_DETAILS[detailsCode.value] ?? '该分区暂时无法读取，其他分区不受影响。',
)
const detailsState = computed(() => {
  if (!data.value) return '暂无可用数据'
  if (stale.value) return '显示上次成功数据，可能已过期'
  return '当前分区不可用，其他分区不受影响'
})
const sourceErrors = computed(() => new Set(data.value?.errors ?? []))
const taskHint = computed(() => {
  if (data.value?.today.tasks_pending != null || data.value?.today.tasks_running != null) {
    return '助手队列'
  }
  return sourceErrors.value.has('tasks_unavailable') ? '任务库不可用' : '暂无数据'
})
const subscriptionHint = computed(() => {
  if (sourceErrors.value.has('subscriptions_partial')) return '部分订阅源不可用'
  if (data.value?.today.subscriptions_due != null) return '未来 24 小时'
  return sourceErrors.value.has('subscriptions_unavailable') ? '订阅源不可用' : '暂无数据'
})
const alertHint = computed(() => {
  if (data.value?.today.alerts != null) return '最近 24 小时'
  return sourceErrors.value.has('alerts_unavailable') ? '告警库不可用' : '暂无数据'
})
const llm = computed(() => data.value?.server.llm ?? null)
const rate = computed(() => data.value?.server.rate ?? null)
const p95Label = computed(() => {
  const value = llm.value
  return value && value.ok > 0 && value.p95_ms != null
    ? `${Math.round(value.p95_ms)} ms`
    : '—'
})
const p95Hint = computed(() => {
  const value = llm.value
  if (!value || value.total <= 0 || value.ok <= 0 || value.p95_ms == null) return '暂无样本'
  const average = value.avg_ms == null ? '—' : `${Math.round(value.avg_ms)} ms`
  return `平均 ${average} · 近 24 小时 ${value.total} 次`
})
const rateLabel = computed(() => {
  const value = rate.value
  return value ? `${value.total_per_min.toFixed(1)} 条/分` : '—'
})
const rateHint = computed(() => {
  const value = rate.value
  if (!value) return '等两次采样'
  const recv = value.recv_per_min == null ? '—' : value.recv_per_min.toFixed(1)
  const sent = value.sent_per_min == null ? '—' : value.sent_per_min.toFixed(1)
  return `收 ${recv} / 发 ${sent} 条/分`
})

function openDetails(zone: Zone) {
  detailsZone.value = zone
  detailsOpen.value = true
}

function retryDetails() {
  detailsOpen.value = false
  void load()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void load()
  timer = window.setInterval(() => {
    if (!document.hidden) void load()
  }, 10000)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  if (timer) window.clearInterval(timer)
  cancel()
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
        <div class="kpi" data-test="kpi-tasks-pending"><span>待处理任务</span><b>{{ number(data?.today.tasks_pending) }}</b><small>{{ taskHint }}</small></div>
        <div class="kpi" data-test="kpi-tasks-running"><span>运行中任务</span><b>{{ number(data?.today.tasks_running) }}</b><small>{{ taskHint }}</small></div>
        <div class="kpi" data-test="kpi-subscriptions-due"><span>订阅到期</span><b>{{ number(data?.today.subscriptions_due) }}</b><small>{{ subscriptionHint }}</small></div>
        <div class="kpi" data-test="kpi-alerts"><span>告警</span><b>{{ number(data?.today.alerts) }}</b><small>{{ alertHint }}</small></div>
      </div>
    </section>

    <section class="card zone" data-test="bot-today">
      <div class="zone-head"><h2>Bot 今日</h2><span class="text-hint">每 10 秒刷新</span></div>
      <div v-if="data?.today && !data.today.ok" class="notice zone-error">
        <span>Bot 今日暂不可用：{{ errorLabel(data.today.error) }}</span>
        <button type="button" class="btn sm" @click="openDetails('today')">查看详情</button>
      </div>
      <div v-else-if="!data" class="notice">Bot 今日暂不可用：数据源未就绪</div>
      <div v-else class="zone-grid">
        <div class="metric"><span>连接</span><strong>{{ connectionLabel }}</strong></div>
        <div class="metric"><span>运行时长</span><strong>{{ uptime(data.bot.uptime) }}</strong></div>
        <div class="metric"><span>今日消息</span><strong>{{ number(data.today.messages) }}</strong></div>
        <div class="metric"><span>今日回复</span><strong>{{ number(data.today.replies) }}</strong></div>
      </div>
      <div class="card-head" style="margin-top: 18px">
        <h2>最近动作</h2>
      </div>
      <ul v-if="data?.recent?.length" class="list-reset recent-list" data-test="recent-list">
        <li v-for="item in data.recent" :key="`${item.at}-${item.title}`" class="recent-item">
          <span>{{ item.title }} <span class="muted">{{ item.detail }}</span></span>
          <a v-if="item.href" :href="item.href">查看</a>
        </li>
      </ul>
      <div v-else class="empty">暂无最近动作</div>
    </section>

    <section class="card zone" data-test="server-monitor">
      <div class="zone-head"><h2>服务器监控</h2><span class="text-hint">采样与历史趋势</span></div>
      <div v-if="data?.server && !data.server.ok" class="notice zone-error">
        <span>服务器监控暂不可用：{{ errorLabel(data.server.error) }}</span>
        <button type="button" class="btn sm" @click="openDetails('server')">查看详情</button>
      </div>
      <div v-else-if="!data" class="notice">服务器监控暂不可用：数据源未就绪</div>
      <div v-else class="zone-grid">
        <div class="metric"><span>CPU</span><strong>{{ data.server.cpu ?? '—' }}%</strong></div>
        <div class="metric"><span>内存</span><strong>{{ data.server.memory ?? '—' }}%</strong></div>
        <div class="metric"><span>磁盘</span><strong>{{ data.server.disk ?? '—' }}%</strong></div>
        <div class="metric"><span>负载</span><strong>{{ data.server.load || '—' }}</strong></div>
        <div class="metric"><span>温度</span><strong>{{ data.server.temp ?? '—' }}°C</strong></div>
        <div class="metric"><span>运行时长</span><strong>{{ uptime(data.server.uptime) }}</strong></div>
        <div class="metric" data-test="server-p95">
          <span>模型延迟 P95</span>
          <strong>{{ p95Label }}</strong>
          <small>{{ p95Hint }}</small>
        </div>
        <div class="metric" data-test="server-rate">
          <span>消息速率</span>
          <strong>{{ rateLabel }}</strong>
          <small>{{ rateHint }}</small>
        </div>
      </div>
    </section>

    <Drawer :open="detailsOpen" :title="detailsTitle" @close="detailsOpen = false">
      <p class="notice error" role="alert">{{ detailsMessage }}</p>
      <dl class="detail-list">
        <div><dt>错误码</dt><dd><code>{{ detailsCode }}</code></dd></div>
        <div>
          <dt>影响范围</dt>
          <dd>{{ detailsZone === 'today' ? '仅 Bot 今日分区' : '仅服务器监控分区' }}</dd>
        </div>
        <div><dt>最后更新</dt><dd>{{ updatedLabel || '—' }}</dd></div>
        <div><dt>数据状态</dt><dd>{{ detailsState }}</dd></div>
      </dl>
      <p class="text-hint">失败分区不会用 0 或历史缓存冒充数据，也不会清空其他分区。</p>
      <div class="dialog-actions">
        <button type="button" class="btn" @click="detailsOpen = false">关闭</button>
        <button type="button" class="btn primary" :disabled="loading" @click="retryDetails">
          重试
        </button>
      </div>
    </Drawer>
  </div>
</template>

<style scoped>
.zone-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.zone-error span {
  min-width: 0;
}
.zone-error .btn {
  margin-left: auto;
}
.detail-list {
  display: grid;
  gap: 10px;
  margin: 16px 0;
}
.detail-list div {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 10px;
}
.detail-list dt {
  color: var(--muted);
}
.detail-list dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>
