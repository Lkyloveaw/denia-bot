<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useApi } from '../../api/useApi'
import { useToast } from '../../composables/useToast'
import SectionCard from '../../components/ui/SectionCard.vue'

type MasterView = { owner_ids: string[] | null; title: string | null }

const api = useApi()
const toast = useToast()
const owners = ref('')
const title = ref('')
const busy = ref(false)

async function load() {
  try {
    const data = await api.get<MasterView>('/api/master-aware')
    owners.value = (data.owner_ids ?? []).join(', ')
    title.value = data.title ?? ''
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '无法读取主人识别配置', 'error')
  }
}

async function save() {
  const list = owners.value
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  if (list.some((item) => !/^[1-9][0-9]{4,19}$/.test(item))) {
    toast.push('主人 QQ 号格式无效', 'error')
    return
  }
  busy.value = true
  try {
    await api.post('/api/master-aware', {
      owner_ids: list.length ? list : null,
      title: title.value.trim() || null,
    })
    toast.push('主人识别设置已保存', 'success')
  } catch (exc) {
    toast.push(exc instanceof Error ? exc.message : '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <SectionCard title="主人识别" description="设置主人 QQ 号与称呼；身份识别始终生效。" icon="◇">
    <div class="form-grid">
      <label class="field">
        <span>主人 QQ 号</span>
        <input v-model="owners" inputmode="numeric" placeholder="多个用逗号隔开；留空沿用已有配置" />
        <small>只接受 5–20 位数字；修改主人身份不会授予管理权限。</small>
      </label>
      <label class="field">
        <span>主人称呼</span>
        <input v-model="title" maxlength="40" placeholder="留空沿用人格配置" />
      </label>
    </div>
    <div class="form-actions">
      <button type="button" class="btn primary" :disabled="busy" @click="save">保存主人识别设置</button>
      <button type="button" class="btn" :disabled="busy" @click="load">刷新</button>
    </div>
  </SectionCard>
</template>
