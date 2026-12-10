<script setup lang="ts">
withDefaults(defineProps<{ tone?: 'good' | 'warn' | 'bad' | 'unknown'; label?: string }>(), {
  tone: 'unknown',
  label: '',
})
</script>

<template>
  <span class="status-line">
    <span class="dot" :data-tone="tone" aria-hidden="true" />
    <span v-if="label">{{ label }}</span>
  </span>
</template>
