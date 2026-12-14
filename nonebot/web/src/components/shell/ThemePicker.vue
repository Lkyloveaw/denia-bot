<script setup lang="ts">
import Dialog from '../ui/Dialog.vue'
import { useThemeStore, type Mode } from '../../stores/theme'

defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()
const theme = useThemeStore()

const modes: Array<{ id: Mode; label: string }> = [
  { id: 'light', label: '亮色' },
  { id: 'dark', label: '暗色' },
  { id: 'system', label: '跟随系统' },
]
</script>

<template>
  <Dialog :open="open" title="主题与外观" description="提供 13 套主题（含 WinUI 云母）；设置保存在本机浏览器。" @close="emit('close')">
    <div class="skin-grid">
      <button
        v-for="skin in theme.skins"
        :key="skin.id"
        type="button"
        class="skin-option"
        :class="{ active: theme.theme === skin.id }"
        :aria-pressed="theme.theme === skin.id"
        @click="theme.setTheme(skin.id)"
      >
        <span class="skin-swatch" :data-preview="skin.id" aria-hidden="true" />
        <span>{{ skin.label }}</span>
      </button>
    </div>
    <div class="mode-row" role="group" aria-label="明暗模式">
      <button
        v-for="mode in modes"
        :key="mode.id"
        type="button"
        class="btn sm"
        :class="{ primary: theme.mode === mode.id }"
        :aria-pressed="theme.mode === mode.id"
        @click="theme.setMode(mode.id)"
      >
        {{ mode.label }}
      </button>
    </div>
  </Dialog>
</template>

<style scoped>
.skin-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
}
.skin-option {
  display: grid;
  gap: 6px;
  padding: 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--surface-2);
  color: var(--text-5);
  text-align: left;
  font-size: var(--fs-12);
}
.skin-option.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}
.skin-swatch {
  display: block;
  height: 38px;
  border: 1px solid var(--line-soft);
  border-radius: 7px;
  background: linear-gradient(135deg, var(--paper), var(--surface-3));
}
.mode-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 16px;
}
@media (max-width: 520px) {
  .skin-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
