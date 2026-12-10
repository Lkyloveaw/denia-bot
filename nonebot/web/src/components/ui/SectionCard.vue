<script setup lang="ts">
withDefaults(defineProps<{ title: string; description?: string; icon?: string }>(), {
  description: '',
  icon: '◈',
})
</script>

<template>
  <section class="card">
    <header class="card-head">
      <span class="card-icon" aria-hidden="true">{{ icon }}</span>
      <div class="card-title-wrap">
        <h2>{{ title }}</h2>
        <p v-if="description" class="section-description">{{ description }}</p>
      </div>
      <div><slot name="actions" /></div>
    </header>
    <slot />
  </section>
</template>
