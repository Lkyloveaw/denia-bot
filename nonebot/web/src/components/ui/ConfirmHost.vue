<script setup lang="ts">
import Dialog from './Dialog.vue'
import { confirmState, useConfirm } from '../../composables/useConfirm'

const { resolve } = useConfirm()
</script>

<template>
  <Dialog
    :open="confirmState.open"
    :title="confirmState.options.title"
    :description="confirmState.options.message"
    @close="resolve(false)"
  >
    <template #actions>
      <button type="button" class="btn" @click="resolve(false)">
        {{ confirmState.options.cancelText ?? '取消' }}
      </button>
      <button
        type="button"
        class="btn"
        :class="confirmState.options.danger ? 'danger' : 'primary'"
        @click="resolve(true)"
      >
        {{ confirmState.options.confirmText ?? '确认' }}
      </button>
    </template>
  </Dialog>
</template>
