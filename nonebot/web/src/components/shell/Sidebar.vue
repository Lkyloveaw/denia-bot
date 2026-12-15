<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useApi } from '../../api/useApi'
import type { MetaResponse } from '../../api/types'
import { useFocusTrap } from '../../composables/useFocusTrap'
import { groups, pageFor, type NavItem } from '../../navigation'
import { useSessionStore } from '../../stores/session'

const props = withDefaults(defineProps<{ open: boolean; modal?: boolean }>(), { modal: false })
const emit = defineEmits<{ close: []; 'open-theme': [] }>()
const router = useRouter()
const api = useApi()
const session = useSessionStore()
const panel = ref<HTMLElement | null>(null)
const modalActive = computed(() => props.modal && props.open)
useFocusTrap(panel, modalActive, () => emit('close'))
const version = ref('')
const botName = ref('达妮娅')
const collapsed = ref<Record<string, boolean>>(readCollapsed())
const favorites = ref<string[]>(readFavorites())

function readCollapsed(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem('dashboard.nav.collapsed')
    const value: unknown = raw ? JSON.parse(raw) : {}
    if (!value || typeof value !== 'object') return {}
    const result: Record<string, boolean> = {}
    for (const [key, on] of Object.entries(value)) if (typeof on === 'boolean') result[key] = on
    return result
  } catch {
    return {}
  }
}

function readFavorites(): string[] {
  try {
    const raw = localStorage.getItem('dashboard.nav.favorites')
    const value: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

function toggleGroup(id: string) {
  collapsed.value[id] = !collapsed.value[id]
  localStorage.setItem('dashboard.nav.collapsed', JSON.stringify(collapsed.value))
}

function toggleFavorite(id: string) {
  favorites.value = favorites.value.includes(id)
    ? favorites.value.filter((item) => item !== id)
    : [...favorites.value, id]
  localStorage.setItem('dashboard.nav.favorites', JSON.stringify(favorites.value))
}

function label(item: NavItem): string {
  return favorites.value.includes(item.id) ? '取消收藏' : '收藏'
}

function gsuidConsoleHref(): string {
  const loc = typeof window === 'undefined' ? null : window.location
  const scheme = loc?.protocol === 'https:' ? 'https:' : 'http:'
  let host = loc?.hostname || '127.0.0.1'
  if (host.includes(':') && !host.startsWith('[')) host = `[${host}]`
  return `${scheme}//${host}:8765/app`
}

async function signOut() {
  try {
    await api.post('/api/logout')
  } catch {
    // the session is cleared locally even if the request fails
  }
  session.reset()
  await router.push('/login')
}

onMounted(async () => {
  try {
    const meta = await api.get<MetaResponse>('/api/meta')
    version.value = meta.version
  } catch {
    version.value = ''
  }
  try {
    const identity = await api.get<{ name: string }>('/api/bot-name')
    if (identity.name) botName.value = identity.name
  } catch {
    // keep the default label when the bot identity is unavailable
  }
})
</script>

<template>
  <aside
    ref="panel"
    class="sidebar"
    :class="{ open }"
    :role="modalActive ? 'dialog' : undefined"
    :aria-modal="modalActive ? 'true' : undefined"
    :aria-hidden="modal && !open ? 'true' : undefined"
    :inert="modal && !open ? true : undefined"
    aria-label="管理导航"
  >
    <div class="brand">
      <span class="brand-mark" aria-hidden="true">✳</span>
      <span>Denia <span class="muted">/ 控制台</span></span>
    </div>
    <div class="bot-card">
      <span class="avatar" aria-hidden="true">{{ botName.slice(0, 1) }}</span>
      <span>
        <strong class="bot-name">{{ botName }}</strong>
        <span class="bot-sub">OneBot · 本地控制台</span>
      </span>
    </div>
    <nav class="nav">
      <section v-for="group in groups" :key="group.id" class="nav-group" :data-group="group.id">
        <button
          type="button"
          class="nav-group-toggle"
          :aria-expanded="!collapsed[group.id]"
          @click="toggleGroup(group.id)"
        >
          <span>{{ group.label }}</span>
          <span aria-hidden="true">{{ collapsed[group.id] ? '▸' : '▾' }}</span>
        </button>
        <template v-if="!collapsed[group.id]">
          <div v-for="item in group.items" :key="item.id" class="nav-row" :data-route="item.route">
            <router-link
              class="nav-link"
              :to="pageFor(item)?.path ?? '/overview'"
              @click="emit('close')"
            >
              <span class="nav-icon" aria-hidden="true">{{ item.icon }}</span>
              <span>{{ item.label }}</span>
            </router-link>
            <button
              type="button"
              class="nav-favorite"
              data-test="favorite"
              :aria-pressed="favorites.includes(item.id)"
              :aria-label="`${label(item)} ${item.label}`"
              :title="label(item)"
              @click="toggleFavorite(item.id)"
            >
              {{ favorites.includes(item.id) ? '★' : '☆' }}
            </button>
          </div>
        </template>
      </section>
      <div class="nav-external">
        <span class="nav-caption">外部服务</span>
        <a
          id="gsuid-console-link"
          class="nav-link external"
          :href="gsuidConsoleHref()"
          target="_blank"
          rel="noopener noreferrer"
          title="gsuid_core WebConsole（独立登录，默认端口 8765）"
          aria-label="打开 gsuid_core 游戏账号控制台（端口 8765）"
          @click="emit('close')"
        >
          <span class="nav-icon" aria-hidden="true">⚙</span>
          <span>游戏账号控制台</span>
          <span class="nav-ext" aria-hidden="true">↗</span>
        </a>
      </div>
    </nav>
    <div class="sidebar-footer">
      <span>版本 {{ version || '—' }}</span>
      <button type="button" class="btn sm" @click="emit('open-theme')">◐ 主题设置</button>
      <button type="button" class="btn sm" @click="signOut">退出登录</button>
    </div>
  </aside>
</template>
