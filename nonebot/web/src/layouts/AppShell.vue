<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import Sidebar from '../components/shell/Sidebar.vue'
import PageHeader from '../components/shell/PageHeader.vue'
import CommandPalette from '../components/shell/CommandPalette.vue'
import ThemePicker from '../components/shell/ThemePicker.vue'
import BasicsGuide from '../components/onboarding/BasicsGuide.vue'
import { groups } from '../navigation'

const route = useRoute()
const main = ref<HTMLElement | null>(null)
const navOpen = ref(false)
const mobile = ref(false)
const themeOpen = ref(false)
const paletteOpen = ref(false)
let media: MediaQueryList | null = null

function syncMobile(matches: boolean) {
  mobile.value = matches
  if (!matches) navOpen.value = false
}

function onMediaChange(event: MediaQueryListEvent) {
  syncMobile(event.matches)
}

function closeNav(returnFocus = true) {
  if (!navOpen.value) return
  navOpen.value = false
  if (returnFocus && mobile.value) {
    void nextTick(() => document.getElementById('nav-toggle')?.focus())
  }
}

function toggleNav() {
  if (navOpen.value) closeNav()
  else navOpen.value = true
}

function skipToMain(event: MouseEvent) {
  event.preventDefault()
  const target = main.value
  if (!target) return
  target.focus()
  target.scrollIntoView({ block: 'start' })
}

const title = computed(() => String(route.meta.title ?? '概览'))
const routeName = computed(() => String(route.name ?? 'overview'))
const groupLabel = computed(() => {
  const direct = groups.find((group) =>
    group.items.some((item) => item.route === routeName.value),
  )?.label
  if (direct) return direct
  if (routeName.value.startsWith('bot.')) return '对话'
  if (routeName.value.startsWith('tools.')) return '工具'
  return ''
})
const descriptions: Record<string, string> = {
  'bot.info': '名称、版本与基础显示；保存后立即生效。',
  'bot.persona': '从预设模板加载人格，或直接编辑 current.jinja2。',
  'bot.model': '维护默认提供商、首选/次选模型与故障切换。',
  'bot.master': '设置主人 QQ 号与称呼；身份识别始终生效。',
  'bot.superusers': '维护能使用管理指令的 QQ 名单。',
  'bot.tokens': '按天查看模型 token 消耗与排名。',
  'tools.generate': '生图与语音入口；未装配 provider 时明确禁用。',
  status: 'Bot 与 QQ 连接、主机资源和重启控制。',
  logs: '运行日志、沟通日志与更新状态。',
  assistant: '任务输入、队列、执行轨迹与结果将在助手 v3 交付。',
  timeline: '统一查看 B 站动态与游戏活动，按来源、账号、会话和时间筛选。',
  memes: '按套管理表情包，批量调整权重与情绪标签。',
  memory: '按用户查看记忆，调整类型、范围与置信度。',
  topics: '按群查看近期关键词与发言统计，并控制是否开启。',
  settings: '修改管理员密码，调整主题、背景与布局。',
  'dev.gallery': '自绘控件与状态总览，仅开发环境使用。',
}
const description = computed(() => descriptions[routeName.value] ?? '')
const eyebrow = computed(() => groupLabel.value || '工作台')

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && navOpen.value) {
    event.preventDefault()
    closeNav()
    return
  }
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    paletteOpen.value = true
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  media = window.matchMedia('(max-width: 800px)')
  syncMobile(media.matches)
  media.addEventListener('change', onMediaChange)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  media?.removeEventListener('change', onMediaChange)
})
</script>

<template>
  <a class="skip-link" href="#main" @click.prevent="skipToMain">跳到主要内容</a>
  <div id="bgLayer" aria-hidden="true" />
  <div class="shell">
    <div v-if="navOpen" class="overlay nav-overlay" @click="closeNav()" />
    <Sidebar
      id="app-sidebar"
      :open="navOpen"
      :modal="mobile"
      @close="closeNav()"
      @open-theme="themeOpen = true"
    />
    <main ref="main" class="workspace" id="main" tabindex="-1">
      <PageHeader
        :title="title"
        :eyebrow="eyebrow"
        :description="description"
        :nav-open="navOpen"
        @toggle-nav="toggleNav"
      >
        <template #actions>
          <button type="button" class="btn sm" @click="paletteOpen = true">⌘K 搜索</button>
          <button type="button" class="btn sm" @click="themeOpen = true">◐ 主题</button>
        </template>
      </PageHeader>
      <router-view />
    </main>
  </div>
  <CommandPalette :open="paletteOpen" @close="paletteOpen = false" />
  <ThemePicker :open="themeOpen" @close="themeOpen = false" />
  <BasicsGuide />
</template>
