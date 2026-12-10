<script setup lang="ts">
import { useToast } from '../../composables/useToast'

const { items, dismiss } = useToast()
</script>

<template>
  <div class="toast-host" role="status" aria-live="polite">
    <button
      v-for="item in items"
      :key="item.id"
      type="button"
      class="toast"
      :class="{ error: item.tone === 'error' }"
      :role="item.tone === 'error' ? 'alert' : 'status'"
      @click="dismiss(item.id)"
    >
      {{ item.message }}
    </button>
  </div>
</template>
