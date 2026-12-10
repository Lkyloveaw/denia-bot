<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { ListboxOption } from './types'

const props = withDefaults(
  defineProps<{
    modelValue: string
    options: ListboxOption[]
    label: string
    placeholder?: string
    allowCustom?: boolean
    disabled?: boolean
  }>(),
  { placeholder: '搜索…', allowCustom: false, disabled: false },
)
const emit = defineEmits<{
  'update:modelValue': [value: string]
  search: [query: string]
}>()

const id = useId().replace(/:/g, '')
const query = ref('')
const open = ref(false)
const active = ref(0)

const filtered = computed(() => {
  const term = query.value.trim().toLowerCase()
  if (!term) return props.options
  return props.options.filter(
    (option) =>
      option.label.toLowerCase().includes(term) ||
      (option.description ?? '').toLowerCase().includes(term),
  )
})
const selected = computed(() => props.options.find((option) => option.value === props.modelValue))

watch(
  () => props.modelValue,
  () => {
    query.value = selected.value?.label ?? ''
  },
  { immediate: true },
)

function select(option: ListboxOption) {
  if (option.disabled) return
  emit('update:modelValue', option.value)
  query.value = option.label
  open.value = false
}

function onInput(event: Event) {
  const value = (event.target as HTMLInputElement).value
  query.value = value
  open.value = true
  active.value = 0
  emit('search', value)
  if (!props.allowCustom) emit('update:modelValue', '')
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    open.value = true
    active.value = Math.min(active.value + 1, filtered.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    active.value = Math.max(active.value - 1, 0)
  } else if (event.key === 'Enter' && open.value) {
    event.preventDefault()
    const option = filtered.value[active.value]
    if (option) select(option)
    else if (props.allowCustom) {
      emit('update:modelValue', query.value.trim())
      open.value = false
    }
  } else if (event.key === 'Escape') {
    open.value = false
  }
}

function onBlur() {
  window.setTimeout(() => {
    open.value = false
  }, 120)
}
</script>

<template>
  <div class="combobox">
    <input
      :id="`${id}-input`"
      type="text"
      role="combobox"
      :aria-label="label"
      :aria-expanded="open"
      :aria-controls="`${id}-listbox`"
      :aria-activedescendant="open && filtered.length ? `${id}-option-${active}` : undefined"
      :value="query"
      :placeholder="placeholder"
      :disabled="disabled"
      autocomplete="off"
      @input="onInput"
      @focus="open = true"
      @keydown="onKeydown"
      @blur="onBlur"
    />
    <ul
      v-if="open && filtered.length"
      :id="`${id}-listbox`"
      class="combobox-popup"
      role="listbox"
      :aria-label="label"
    >
      <li
        v-for="(option, index) in filtered"
        :id="`${id}-option-${index}`"
        :key="option.value"
        role="option"
        class="combobox-option"
        :class="{ active: index === active }"
        :aria-selected="option.value === modelValue"
        @mousedown.prevent="select(option)"
        @mouseenter="active = index"
      >
        {{ option.label }}
      </li>
    </ul>
  </div>
</template>

<style scoped>
.combobox {
  position: relative;
}
.combobox input {
  width: 100%;
  min-height: var(--control-h);
  padding: 8px 12px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-9);
  background: var(--surface-3);
  color: var(--ink);
}
.combobox-popup {
  position: absolute;
  z-index: 40;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  max-height: 240px;
  overflow: auto;
  margin: 0;
  padding: 4px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--paper);
  box-shadow: var(--shadow-dialog);
  list-style: none;
}
.combobox-option {
  padding: 8px 10px;
  border-radius: var(--r-8);
  cursor: pointer;
}
.combobox-option.active,
.combobox-option:hover {
  background: var(--nav-active-bg);
}
</style>
