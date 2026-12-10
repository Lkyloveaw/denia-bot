<script setup lang="ts">
defineProps<{
  title: string
  eyebrow?: string
  description?: string
  navOpen?: boolean
}>()
const emit = defineEmits<{ 'toggle-nav': [] }>()
</script>

<template>
  <header class="page-head">
    <div class="head-left">
      <button
        id="nav-toggle"
        type="button"
        class="btn nav-toggle"
        aria-label="打开导航"
        aria-controls="app-sidebar"
        :aria-expanded="navOpen ? 'true' : 'false'"
        @click="emit('toggle-nav')"
      >
        ☰
      </button>
      <div>
        <div v-if="eyebrow" class="eyebrow">{{ eyebrow }}</div>
        <h1>{{ title }}</h1>
        <p v-if="description" class="page-desc">{{ description }}</p>
      </div>
    </div>
    <div class="head-right">
      <slot name="actions" />
    </div>
  </header>
</template>
