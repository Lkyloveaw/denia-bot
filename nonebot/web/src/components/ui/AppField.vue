<script setup lang="ts">
defineProps<{
  id: string
  label: string
  hint?: string
  error?: string
}>()
</script>

<template>
  <label class="field" :for="id">
    <span>{{ label }}</span>
    <slot />
    <small v-if="error" class="error">{{ error }}</small>
    <small v-else-if="hint">{{ hint }}</small>
  </label>
</template>
