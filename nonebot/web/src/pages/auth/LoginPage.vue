<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { login } from '../../api/session'
import { useSessionStore } from '../../stores/session'

const router = useRouter()
const route = useRoute()
const session = useSessionStore()
const password = ref('')
const error = ref('')
const busy = ref(false)

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const data = await login(password.value)
    session.set({ csrf: data.csrf, must_change: data.must_change })
    if (data.must_change) await router.replace('/setup')
    else await router.replace(String(route.query.next ?? '/overview'))
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '登录失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="auth-wrap">
    <div class="auth-card">
      <div class="brand-mark" aria-hidden="true">✳</div>
      <h1>欢迎回来</h1>
      <p>登录管理控制台，继续照看你的机器人。</p>
      <form @submit.prevent="submit">
        <label>
          管理员密码
          <input
            v-model="password"
            type="password"
            autocomplete="current-password"
            placeholder="请输入密码"
            required
          />
        </label>
        <p v-if="error" class="auth-error" role="alert">{{ error }}</p>
        <button class="btn primary" type="submit" :disabled="busy">
          {{ busy ? '正在登录…' : '登录控制台　→' }}
        </button>
      </form>
    </div>
  </div>
</template>
