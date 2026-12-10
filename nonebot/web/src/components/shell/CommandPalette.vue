<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { allItems, hrefFor, pageFor, type NavItem } from '../../navigation'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()
const router = useRouter()
const input = ref<HTMLInputElement | null>(null)
const query = ref('')
const active = ref(0)
const recent = ref<string[]>(read('dashboard.nav.recent'))
const favorites = ref<string[]>(read('dashboard.nav.favorites'))

function read(key: string): string[] {
  try {
    const raw = localStorage.getItem(key)
    const value: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

const results = computed(() => {
  const term = query.value.trim().toLowerCase()
  if (!term) {
    const preferred = [...favorites.value, ...recent.value]
    return allItems().sort((a, b) => {
      const ai = preferred.indexOf(a.id)
      const bi = preferred.indexOf(b.id)
      return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi)
    })
  }
  return allItems().filter((item) =>
    [item.label, item.route, ...(item.keywords ?? [])]
      .join(' ')
      .toLowerCase()
      .includes(term),
  )
})

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    query.value = ''
    active.value = 0
    await nextTick()
    input.value?.focus()
  },
)

function go(item: NavItem) {
  recent.value = [item.id, ...recent.value.filter((id) => id !== item.id)].slice(0, 5)
  localStorage.setItem('dashboard.nav.recent', JSON.stringify(recent.value))
  emit('close')
  if (item.status === 'legacy') {
    window.location.href = hrefFor(item)
    return
  }
  const page = pageFor(item)
  if (page) void router.push(page.path)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    active.value = Math.min(active.value + 1, results.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    active.value = Math.max(active.value - 1, 0)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const item = results.value[active.value]
    if (item) go(item)
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="overlay" @click.self="emit('close')" />
    <div v-if="open" class="palette" role="dialog" aria-modal="true" aria-label="搜索与跳转">
      <input
        ref="input"
        v-model="query"
        type="search"
        placeholder="搜索页面、设置或功能…"
        aria-label="搜索页面"
        @keydown="onKeydown"
        @input="active = 0"
      />
      <div class="palette-list" role="listbox">
        <button
          v-for="(item, index) in results"
          :key="item.id"
          type="button"
          class="palette-item"
          role="option"
          :aria-selected="index === active"
          @mouseenter="active = index"
          @click="go(item)"
        >
          <span>{{ item.icon }} {{ item.label }}</span>
          <span v-if="item.status === 'legacy'" class="nav-badge">旧版</span>
        </button>
        <div v-if="results.length === 0" class="empty">没有匹配项</div>
      </div>
    </div>
  </Teleport>
</template>
