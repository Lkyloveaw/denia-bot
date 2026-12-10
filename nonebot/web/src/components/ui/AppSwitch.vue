<script setup lang="ts">
defineProps<{
  modelValue: boolean
  label: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>

<template>
  <label class="switch">
    <input
      type="checkbox"
      role="switch"
      :checked="modelValue"
      :aria-label="label"
      @change="emit('update:modelValue', ($event.target as HTMLInputElement).checked)"
    />
    <span>{{ label }}</span>
  </label>
</template>
