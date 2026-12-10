<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from './layouts/AppShell.vue'
import ToastHost from './components/ui/ToastHost.vue'
import ConfirmHost from './components/ui/ConfirmHost.vue'
import { useSessionStore } from './stores/session'

const route = useRoute()
const session = useSessionStore()
const useShell = computed(
  () => !route.meta.public && session.authenticated && !session.mustChange,
)
</script>

<template>
  <AppShell v-if="useShell" />
  <router-view v-else />
  <ToastHost />
  <ConfirmHost />
</template>
