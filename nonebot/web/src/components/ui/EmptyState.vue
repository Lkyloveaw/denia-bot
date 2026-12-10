<script setup lang="ts">
defineProps<{ title?: string; description?: string }>()
</script>

<template>
  <div class="empty">
    <strong v-if="title">{{ title }}</strong>
    <p v-if="description" class="text-hint">{{ description }}</p>
    <slot />
  </div>
</template>
