<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useApi } from '../../api/useApi'
import { useToast } from '../../composables/useToast'

type Onboarding = { basics_pending: boolean; basics_step: number }

const steps = [
  { path: '/bot/info', label: '基本信息' },
  { path: '/bot/persona', label: '人格模板' },
  { path: '/bot/model', label: '模型设置' },
  { path: '/bot/master', label: '主人识别' },
  { path: '/bot/superusers', label: '超级管理员' },
]

const api = useApi()
const toast = useToast()
const route = useRoute()
const router = useRouter()
const visible = ref(false)
const step = ref(0)
const busy = ref(false)

onMounted(async () => {
  try {
    const data = await api.get<Onboarding>('/api/onboarding')
    visible.value = Boolean(data.basics_pending)
    step.value = Math.max(0, Math.min(Number(data.basics_step) || 0, steps.length - 1))
  } catch {
    visible.value = false
  }
})

watch(
  () => route.path,
  (path) => {
    const index = steps.findIndex((item) => path.startsWith(item.path))
    if (index >= 0) step.value = index
  },
)

async function persist() {
  try {
    await api.post('/api/onboarding', { basics_step: step.value })
  } catch {
    // onboarding progress is best-effort; navigation still works
  }
}

async function go(index: number) {
  const next = Math.max(0, Math.min(index, steps.length - 1))
  step.value = next
  await persist()
  await router.push(steps[next].path)
}

async function next() {
  if (step.value < steps.length - 1) {
    await go(step.value + 1)
  } else {
    await complete()
  }
}

async function complete() {
  busy.value = true
  try {
    await api.post('/api/onboarding', { basics_done: true })
    visible.value = false
    toast.push('Bot 基本设置已完成', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '引导状态保存失败', 'error')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="visible" class="basics-guide" role="status" aria-live="polite">
    <div>
      <strong>首次设置 {{ step + 1 }}/{{ steps.length }}：{{ steps[step].label }}</strong>
      <p class="text-hint">按「下一步」依次完成 Bot 基本设置；也可以稍后跳过。</p>
    </div>
    <div class="basics-guide-actions">
      <button type="button" class="btn sm" :disabled="busy || step === 0" @click="go(step - 1)">
        上一步
      </button>
      <button type="button" class="btn sm primary" :disabled="busy" @click="next">
        {{ step === steps.length - 1 ? '完成' : '下一步' }}
      </button>
      <button type="button" class="btn sm ghost" :disabled="busy" @click="complete">跳过</button>
    </div>
  </div>
</template>

<style scoped>
.basics-guide {
  position: fixed;
  left: 50%;
  bottom: 16px;
  z-index: 45;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  width: min(920px, calc(100vw - 32px));
  transform: translateX(-50%);
  padding: 12px 16px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-12);
  background: var(--paper);
  box-shadow: var(--shadow-dialog);
}
.basics-guide p {
  margin: 2px 0 0;
}
.basics-guide-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
@media (max-width: 700px) {
  .basics-guide {
    align-items: stretch;
    flex-direction: column;
  }
}
</style>
