<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { login, setupPassword } from '../../api/session'
import { useSessionStore } from '../../stores/session'

const router = useRouter()
const session = useSessionStore()
const password = ref('')
const confirm = ref('')
const error = ref('')
const busy = ref(false)

async function submit() {
  if (busy.value) return
  if (password.value.length < 12) {
    error.value = '密码至少 12 位'
    return
  }
  if (password.value !== confirm.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  busy.value = true
  error.value = ''
  try {
    await setupPassword(password.value, confirm.value)
    const data = await login(password.value)
    session.set({ csrf: data.csrf, must_change: false })
    await router.replace('/overview')
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '设置失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="auth-wrap">
    <div class="auth-card">
      <div class="brand-mark" aria-hidden="true">✳</div>
      <h1>首次设置密码</h1>
      <p>这是首次登录。设置 12 至 256 位管理员密码后，继续完成 Bot 基本设置。</p>
      <form @submit.prevent="submit">
        <label>
          新密码
          <input
            v-model="password"
            type="password"
            autocomplete="new-password"
            minlength="12"
            maxlength="256"
            placeholder="至少 12 位"
            required
          />
        </label>
        <label>
          确认新密码
          <input
            v-model="confirm"
            type="password"
            autocomplete="new-password"
            minlength="12"
            maxlength="256"
            placeholder="再次输入密码"
            required
          />
        </label>
        <p v-if="error" class="auth-error" role="alert">{{ error }}</p>
        <button class="btn primary" type="submit" :disabled="busy">
          {{ busy ? '正在保存…' : '设置并进入控制台' }}
        </button>
      </form>
    </div>
  </div>
</template>
