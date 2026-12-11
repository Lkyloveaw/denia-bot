<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

type MenuItem = { id: string; label: string; disabled?: boolean; danger?: boolean }

const props = defineProps<{ items: MenuItem[] }>()
const emit = defineEmits<{ select: [id: string] }>()
const open = ref(false)
const x = ref(0)
const y = ref(0)
const active = ref(0)
const root = ref<HTMLElement | null>(null)
let trigger: HTMLElement | null = null

function currentTrigger(): HTMLElement | null {
  const element = document.activeElement
  if (element instanceof HTMLElement && root.value?.contains(element)) return element
  return (
    root.value?.querySelector<HTMLElement>(
      'button, a[href], [tabindex]:not([tabindex="-1"])',
    ) ?? null
  )
}

function openAt(left: number, top: number) {
  trigger = currentTrigger()
  x.value = Math.min(left, window.innerWidth - 220)
  y.value = Math.min(top, window.innerHeight - 40 - props.items.length * 34)
  active.value = 0
  open.value = true
}

function close(returnFocus = false) {
  open.value = false
  const target = trigger
  trigger = null
  if (returnFocus) target?.focus()
}

function choose(item: MenuItem) {
  if (item.disabled) return
  emit('select', item.id)
  close()
}

function onKeydown(event: KeyboardEvent) {
  if ((event.shiftKey && event.key === 'F10') || event.key === 'ContextMenu') {
    event.preventDefault()
    const rect = root.value?.getBoundingClientRect()
    openAt(rect?.left ?? 0, rect?.bottom ?? 0)
    return
  }
  if (!open.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close(true)
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    active.value = Math.min(active.value + 1, props.items.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    active.value = Math.max(active.value - 1, 0)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const item = props.items[active.value]
    if (item) choose(item)
  }
}

function onDocumentClick(event: MouseEvent) {
  if (open.value && !(event.target as HTMLElement).closest('.context-menu')) close()
}

onMounted(() => document.addEventListener('pointerdown', onDocumentClick))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onDocumentClick))

defineExpose({ openAt, close })
</script>

<template>
  <div ref="root" class="context-menu-anchor" @contextmenu.prevent="openAt($event.clientX, $event.clientY)" @keydown="onKeydown">
    <slot />
  </div>
  <Teleport to="body">
    <div
      v-if="open"
      class="context-menu"
      role="menu"
      :style="{ position: 'fixed', left: `${x}px`, top: `${y}px`, zIndex: 90 }"
    >
      <button
        v-for="(item, index) in items"
        :key="item.id"
        type="button"
        role="menuitem"
        class="context-item"
        :class="{ active: index === active, danger: item.danger }"
        :disabled="item.disabled"
        @mouseenter="active = index"
        @click="choose(item)"
      >
        {{ item.label }}
      </button>
    </div>
  </Teleport>
</template>

<style scoped>
.context-menu {
  min-width: 180px;
  padding: 4px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--paper);
  box-shadow: var(--shadow-dialog);
}
.context-item {
  display: block;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: var(--r-8);
  background: transparent;
  color: var(--ink);
  text-align: left;
  font-size: var(--fs-13);
}
.context-item.active,
.context-item:hover {
  background: var(--nav-active-bg);
}
.context-item.danger {
  color: var(--danger);
}
</style>
