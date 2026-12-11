<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import type { ListboxOption } from './types'

const props = withDefaults(
  defineProps<{
    modelValue: string
    options: ListboxOption[]
    label: string
    disabled?: boolean
  }>(),
  { disabled: false },
)
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const id = useId().replace(/:/g, '')
const open = ref(false)
const active = ref(0)

const selected = computed(() => props.options.find((option) => option.value === props.modelValue))
const enabled = computed(() => props.options.filter((option) => !option.disabled))

function openList() {
  if (props.disabled) return
  open.value = true
  const index = props.options.findIndex((option) => option.value === props.modelValue)
  active.value = Math.max(0, index)
}

function close() {
  open.value = false
}

function choose(option: ListboxOption) {
  if (option.disabled) return
  emit('update:modelValue', option.value)
  close()
}

function move(delta: number) {
  if (!open.value) {
    openList()
    return
  }
  if (enabled.value.length === 0) return
  const current = props.options[active.value]?.value
  let index = enabled.value.findIndex((option) => option.value === current)
  index = (index + delta + enabled.value.length) % enabled.value.length
  active.value = props.options.indexOf(enabled.value[index])
}

function typeahead(key: string) {
  const term = key.toLocaleLowerCase()
  const entries = props.options
    .map((option, index) => ({ option, index }))
    .filter(({ option }) => !option.disabled)
  if (entries.length === 0) return
  const current = open.value
    ? active.value
    : props.options.findIndex((option) => option.value === props.modelValue)
  const ordered = [
    ...entries.filter(({ index }) => index > current),
    ...entries.filter(({ index }) => index <= current),
  ]
  const match = ordered.find(({ option }) => option.label.toLocaleLowerCase().startsWith(term))
  if (!match) return
  open.value = true
  active.value = match.index
}

function onKeydown(event: KeyboardEvent) {
  if (props.disabled || event.isComposing) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    move(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    move(-1)
  } else if (event.key === 'Home' && open.value) {
    event.preventDefault()
    const first = enabled.value[0]
    if (first) active.value = props.options.indexOf(first)
  } else if (event.key === 'End' && open.value) {
    event.preventDefault()
    const last = enabled.value[enabled.value.length - 1]
    if (last) active.value = props.options.indexOf(last)
  } else if ((event.key === 'Enter' || event.key === ' ') && open.value) {
    event.preventDefault()
    const option = props.options[active.value]
    if (option) choose(option)
  } else if (event.key === 'Escape') {
    open.value = false
  } else if (
    event.key.length === 1 &&
    event.key !== ' ' &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.altKey
  ) {
    event.preventDefault()
    typeahead(event.key)
  }
}
</script>

<template>
  <div class="listbox">
    <button
      type="button"
      class="field-control listbox-button"
      :disabled="disabled"
      :aria-label="label"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="`${id}-listbox`"
      :aria-activedescendant="open && options.length ? `${id}-option-${active}` : undefined"
      @click="open ? close() : openList()"
      @keydown="onKeydown"
    >
      <span>{{ selected?.label ?? label }}</span>
      <span aria-hidden="true">▾</span>
    </button>
    <ul
      v-if="open"
      :id="`${id}-listbox`"
      class="listbox-popup"
      role="listbox"
      :aria-label="label"
    >
      <li
        v-for="(option, index) in options"
        :id="`${id}-option-${index}`"
        :key="option.value"
        role="option"
        class="listbox-option"
        :class="{ active: index === active, disabled: option.disabled }"
        :aria-selected="option.value === modelValue"
        :aria-disabled="option.disabled"
        @mouseenter="active = index"
        @click="choose(option)"
      >
        <span>{{ option.label }}</span>
        <small v-if="option.description">{{ option.description }}</small>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.listbox {
  position: relative;
  min-width: 0;
}
.listbox-button {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: var(--control-h);
  padding: 8px 12px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-9);
  background: var(--surface-3);
  color: var(--ink);
  text-align: left;
}
.listbox-popup {
  position: absolute;
  z-index: 40;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  max-height: 260px;
  overflow: auto;
  margin: 0;
  padding: 4px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--paper);
  box-shadow: var(--shadow-dialog);
  list-style: none;
}
.listbox-option {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--r-8);
  cursor: pointer;
}
.listbox-option.active,
.listbox-option:hover {
  background: var(--nav-active-bg);
}
.listbox-option.disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.listbox-option small {
  color: var(--text-8);
  font-size: var(--fs-11);
}
</style>
