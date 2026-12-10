<script setup lang="ts">
withDefaults(
  defineProps<{
    variant?: 'primary' | 'secondary' | 'danger' | 'ghost'
    size?: 'sm' | 'md'
    type?: 'button' | 'submit' | 'reset'
    disabled?: boolean
  }>(),
  { variant: 'secondary', size: 'md', type: 'button', disabled: false },
)
</script>

<template>
  <button
    :type="type"
    class="btn"
    :class="[variant, size === 'sm' ? 'sm' : '']"
    :disabled="disabled"
  >
    <slot />
  </button>
</template>
