<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import SectionCard from '../../components/ui/SectionCard.vue'

type SuperusersView = { users: string[]; source: string; max: number }

const api = useApi()
const toast = useToast()
const { ask } = useConfirm()
const users = ref<string[]>([])
const source = ref('')
const max = ref(50)
const input = ref('')
const busy = ref(false)

async function load() {
  try {
    const data = await api.get<SuperusersView>('/api/superusers')
    users.value = data.users
    source.value = data.source
    max.value = data.max
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '无法读取管理员名单', 'error')
  }
}

function add() {
  const value = input.value.trim()
  if (!/^[1-9][0-9]{4,19}$/.test(value)) {
    toast.push('QQ 号格式无效', 'error')
    return
  }
  if (users.value.includes(value)) return
  if (users.value.length >= max.value) {
    toast.push(`最多 ${max.value} 个管理员`, 'error')
    return
  }
  users.value = [...users.value, value]
  input.value = ''
}

function remove(value: string) {
  users.value = users.value.filter((item) => item !== value)
}

async function save() {
  busy.value = true
  try {
    await api.post('/api/superusers', { users: users.value })
    await load()
    toast.push('管理员名单已保存，最多 30 秒生效', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

async function reset() {
  const ok = await ask({
    title: '回退到 .env',
    message: '删除面板名单，回退到 .env 的 SUPERUSERS。继续？',
    confirmText: '回退',
    danger: true,
  })
  if (!ok) return
  busy.value = true
  try {
    await api.post('/api/superusers', { reset: true })
    await load()
    toast.push('已回退到 .env', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '回退失败', 'error')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <SectionCard title="超级管理员" description="能用限流、换模型、查看状态、解析开关等管理指令的 QQ 号。" icon="⚑">
    <div class="form-actions" style="margin-top: 0">
      <input v-model="input" inputmode="numeric" placeholder="QQ 号" aria-label="新增管理员 QQ 号" style="min-height: var(--control-h); padding: 8px 12px; border: 1px solid var(--line-mid); border-radius: var(--r-9); background: var(--surface-3)" />
      <button type="button" class="btn primary" @click="add">添加</button>
      <span class="hint">来源：{{ source || '—' }}；{{ users.length }}/{{ max }}</span>
    </div>
    <ul class="list-reset recent-list" style="margin-top: 14px">
      <li v-for="user in users" :key="user" class="recent-item">
        <span>{{ user }}</span>
        <button type="button" class="btn sm danger" @click="remove(user)">移除</button>
      </li>
      <li v-if="users.length === 0" class="empty">名单为空；管理指令将不可用。</li>
    </ul>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy" @click="save">保存名单</button>
      <button type="button" class="btn" :disabled="busy" @click="reset">回退到 .env</button>
    </div>
  </SectionCard>
</template>
