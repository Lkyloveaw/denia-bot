<script setup lang="ts">
import { ref } from 'vue'

const props = withDefaults(
  defineProps<{
    accept?: string
    maxSize?: number
    multiple?: boolean
    label?: string
  }>(),
  { accept: '*', maxSize: 5 * 1024 * 1024, multiple: false, label: '拖拽文件到这里，或点击选择' },
)
const emit = defineEmits<{ files: [files: File[]]; reject: [message: string] }>()
const input = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

function matches(file: File): boolean {
  if (!props.accept || props.accept === '*') return true
  return props.accept.split(',').some((raw) => {
    const pattern = raw.trim()
    if (!pattern) return false
    if (pattern.startsWith('.')) return file.name.toLowerCase().endsWith(pattern.toLowerCase())
    if (pattern.endsWith('/*')) return file.type.startsWith(pattern.slice(0, -1))
    return file.type === pattern
  })
}

function acceptFiles(list: FileList | null) {
  if (!list) return
  const files = Array.from(list)
  const accepted = files.filter((file) => matches(file) && file.size <= props.maxSize)
  const rejected = files.length - accepted.length
  if (rejected > 0) emit('reject', `已忽略 ${rejected} 个不符合类型或大小限制的文件`)
  if (accepted.length) emit('files', props.multiple ? accepted : accepted.slice(0, 1))
  if (input.value) input.value.value = ''
}

function onDrop(event: DragEvent) {
  event.preventDefault()
  dragging.value = false
  acceptFiles(event.dataTransfer?.files ?? null)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    input.value?.click()
  }
}
</script>

<template>
  <div
    class="dropzone"
    :class="{ dragging }"
    role="button"
    tabindex="0"
    :aria-label="label"
    @click="input?.click()"
    @keydown="onKeydown"
    @dragover.prevent="dragging = true"
    @dragleave.prevent="dragging = false"
    @drop="onDrop"
  >
    <span class="dropzone-icon" aria-hidden="true">↥</span>
    <span>{{ label }}</span>
    <small class="text-hint">支持 {{ accept }}，单个不超过 {{ Math.round(maxSize / 1024 / 1024) }} MB</small>
    <input
      ref="input"
      class="sr-only"
      type="file"
      :accept="accept === '*' ? undefined : accept"
      :multiple="multiple"
      tabindex="-1"
      @change="acceptFiles(($event.target as HTMLInputElement).files)"
    />
  </div>
</template>

<style scoped>
.dropzone {
  display: grid;
  place-items: center;
  gap: 4px;
  padding: 22px;
  border: 1.5px dashed var(--line-strong);
  border-radius: var(--r-12);
  background: var(--surface-2);
  color: var(--text-5);
  text-align: center;
  cursor: pointer;
}
.dropzone.dragging {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.dropzone-icon {
  font-size: 22px;
  color: var(--accent);
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
</style>
