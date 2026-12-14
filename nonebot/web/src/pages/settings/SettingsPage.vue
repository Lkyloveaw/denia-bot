<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useApi } from '../../api/useApi'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import { useSessionStore } from '../../stores/session'
import type { ThemeId } from '../../design/skins'
import {
  useThemeStore,
  type BackgroundPreset,
  type IconColor,
  type Mode,
  type SidebarLayout,
  type Style,
} from '../../stores/theme'
import AppButton from '../../components/ui/AppButton.vue'
import AppField from '../../components/ui/AppField.vue'
import Listbox from '../../components/ui/Listbox.vue'
import SectionCard from '../../components/ui/SectionCard.vue'
import type { ListboxOption } from '../../components/ui/types'

type Preset = { name: string; builtin: boolean; config: unknown }

const MODE_OPTIONS: Array<{ value: Mode; label: string }> = [
  { value: 'system', label: '跟随系统' },
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
]
const STYLE_OPTIONS: Array<{ value: Style; label: string }> = [
  { value: 'comfortable', label: '舒适' },
  { value: 'compact', label: '紧凑' },
  { value: 'large', label: '宽松' },
]
const SIDEBAR_OPTIONS: Array<{ value: SidebarLayout; label: string }> = [
  { value: 'docked', label: '贴边' },
  { value: 'floating', label: '悬浮卡片' },
  { value: 'line', label: '仅分割线' },
]
const ICON_OPTIONS: Array<{ value: IconColor; label: string }> = [
  { value: 'colored', label: '跟随主题' },
  { value: 'white', label: '白色' },
  { value: 'black', label: '黑色' },
]
const BACKGROUND_OPTIONS: ListboxOption[] = [
  { value: 'none', label: '主题默认' },
  { value: 'paper', label: '纸张' },
  { value: 'dawn', label: '晨光' },
  { value: 'forest', label: '森林' },
  { value: 'night', label: '夜航' },
  { value: 'grid', label: '网格' },
]
const SKIN_SWATCHES: Record<string, string> = {
  default: 'linear-gradient(135deg,#faf9f5,#c66e4e)',
  macos: 'linear-gradient(135deg,#1c1c1e,#0a84ff)',
  neumorphism: 'linear-gradient(135deg,#e0e5ec,#6d5dfc)',
  ghibli: 'linear-gradient(135deg,#85cdca,#f4e4bc)',
  watercolor: 'linear-gradient(135deg,#4a6fa5,#e8a87c)',
  photo: 'linear-gradient(135deg,#0c0d10,#e8b04b)',
  korean: 'linear-gradient(135deg,#faf9f7,#d4a5a5 55%,#a8c5b8)',
  shader: 'linear-gradient(135deg,#08090d,#7c5cff 45%,#22d3ee 72%,#f472b6)',
  holy: 'linear-gradient(135deg,#fff,#3b82f6)',
  scandi: 'linear-gradient(135deg,#c9a88c,#557b79)',
  liquid: 'linear-gradient(135deg,#c7e4e5,#8fc7b3 45%,#fff)',
  academia: 'linear-gradient(135deg,#8b7355,#5c4033)',
  winui: 'linear-gradient(135deg,#0067c0,#fbfbfb 52%,#60cdff)',
}
const BACKGROUND_LABELS: Record<string, string> = {
  none: '主题默认',
  preset: '预设背景',
  url: '图片链接背景',
  upload: '本地上传背景',
}
const MAX_BACKGROUND_BYTES = 5 * 1024 * 1024
const PASSWORD_MIN = 12
const PASSWORD_MAX = 256

const router = useRouter()
const api = useApi()
const session = useSessionStore()
const theme = useThemeStore()
const toast = useToast()
const { ask } = useConfirm()

const newPassword = ref('')
const repeatPassword = ref('')
const passwordError = ref('')
const passwordBusy = ref(false)

const presets = ref<Preset[]>([])
const presetsLoading = ref(false)
const presetsError = ref('')
const presetMessage = ref('')
const presetName = ref('')
const presetOverwrite = ref(false)
const presetBusy = ref('')
const backgroundUrl = ref('')
const backgroundMessage = ref('')
const backgroundUploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const backgroundSelection = computed(() =>
  theme.background.kind === 'preset' ? theme.background.preset : 'none',
)
const backgroundSummary = computed(
  () => BACKGROUND_LABELS[theme.background.kind] ?? '主题默认',
)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function errorText(exc: unknown, fallback: string): string {
  return exc instanceof Error && exc.message ? exc.message : fallback
}

async function submitPassword(): Promise<void> {
  if (passwordBusy.value) return
  passwordError.value = ''
  if (newPassword.value.length < PASSWORD_MIN || newPassword.value.length > PASSWORD_MAX) {
    passwordError.value = `密码长度须为 ${PASSWORD_MIN} 到 ${PASSWORD_MAX} 位`
    return
  }
  if (newPassword.value !== repeatPassword.value) {
    passwordError.value = '两次输入的密码不一致'
    return
  }
  passwordBusy.value = true
  try {
    await api.post('/api/password', { password: newPassword.value })
    newPassword.value = ''
    repeatPassword.value = ''
    session.reset()
    toast.push('密码已修改，请使用新密码登录', 'success')
    await router.replace('/login')
  } catch (exc) {
    passwordError.value = errorText(exc, '密码修改失败')
  } finally {
    passwordBusy.value = false
  }
}

function themeConfig(): Record<string, unknown> {
  return {
    mode: theme.mode,
    skin: theme.theme,
    style: theme.style,
    background: { ...theme.background },
    misc: {
      radius: theme.radius,
      sidebarLayout: theme.sidebarLayout,
      iconColor: theme.iconColor,
    },
  }
}

async function loadPresets(): Promise<void> {
  presetsLoading.value = true
  presetsError.value = ''
  try {
    const data = await api.get<unknown>('/api/theme/presets')
    const value = isRecord(data) ? data : {}
    presets.value = Array.isArray(value.presets)
      ? value.presets.flatMap((entry): Preset[] => {
          if (!isRecord(entry) || typeof entry.name !== 'string' || !entry.name) return []
          return [{ name: entry.name, builtin: entry.builtin === true, config: entry.config }]
        })
      : []
    const invalid = Array.isArray(value.invalid)
      ? value.invalid.filter((item): item is string => typeof item === 'string')
      : []
    if (invalid.length) presetsError.value = `有 ${invalid.length} 个预设无法解析：${invalid.join('、')}`
  } catch (exc) {
    presetsError.value = errorText(exc, '主题预设加载失败')
  } finally {
    presetsLoading.value = false
  }
}

async function savePreset(): Promise<void> {
  const name = presetName.value.trim()
  if (!name) {
    presetsError.value = '请输入预设名称'
    return
  }
  if (presets.value.some((preset) => preset.name === name && preset.builtin)) {
    presetsError.value = '内置预设名保留，请换一个名称'
    return
  }
  if (presets.value.some((preset) => preset.name === name) && !presetOverwrite.value) {
    presetsError.value = '同名预设已存在，勾选覆盖后再保存'
    return
  }
  presetBusy.value = 'save'
  presetsError.value = ''
  try {
    await api.post('/api/theme/presets', {
      name,
      config: themeConfig(),
      overwrite: presetOverwrite.value,
    })
    presetName.value = ''
    presetOverwrite.value = false
    await loadPresets()
    presetMessage.value = `已保存「${name}」`
  } catch (exc) {
    presetsError.value = errorText(exc, '主题预设保存失败')
  } finally {
    presetBusy.value = ''
  }
}

async function applyPreset(preset: Preset): Promise<void> {
  presetBusy.value = `apply:${preset.name}`
  presetsError.value = ''
  try {
    const data = await api.post<unknown>('/api/theme/presets/apply', { name: preset.name })
    theme.applyPreset(isRecord(data) ? data.config : null)
    presetMessage.value = `已应用「${preset.name}」`
    await loadPresets()
  } catch (exc) {
    presetsError.value = errorText(exc, '主题预设应用失败')
  } finally {
    presetBusy.value = ''
  }
}

async function deletePreset(preset: Preset): Promise<void> {
  const ok = await ask({
    title: '删除主题预设',
    message: `删除预设「${preset.name}」？`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  presetBusy.value = `delete:${preset.name}`
  presetsError.value = ''
  try {
    await api.post('/api/theme/presets/delete', { name: preset.name })
    presetMessage.value = `已删除「${preset.name}」`
    await loadPresets()
  } catch (exc) {
    presetsError.value = errorText(exc, '主题预设删除失败')
  } finally {
    presetBusy.value = ''
  }
}

function chooseTheme(themeId: ThemeId): void {
  theme.setTheme(themeId)
}

function chooseBackgroundPreset(value: string): void {
  const scope = theme.background.scope
  if (value === 'none') {
    theme.setBackground({ kind: 'none', preset: 'paper', value: '', scope })
    backgroundMessage.value = '已恢复主题默认'
    return
  }
  theme.setBackground({ kind: 'preset', preset: value as BackgroundPreset, value: '', scope })
  backgroundMessage.value = '已应用预设背景'
}

function applyBackgroundUrl(): void {
  const value = backgroundUrl.value.trim()
  if (!value) {
    backgroundMessage.value = '请输入图片 URL'
    return
  }
  if (/["\\\r\n]/.test(value)) {
    backgroundMessage.value = 'URL 不能包含引号、反斜杠或换行'
    return
  }
  let url: URL
  try {
    url = new URL(value, window.location.href)
  } catch {
    backgroundMessage.value = 'URL 格式无效'
    return
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    backgroundMessage.value = '仅支持 http 或 https 图片'
    return
  }
  theme.setBackground({ kind: 'url', value: url.href })
  backgroundMessage.value = '已应用图片链接'
}

async function uploadBackground(): Promise<void> {
  const file = fileInput.value?.files?.[0]
  if (!file) {
    backgroundMessage.value = '请先选择图片'
    return
  }
  if (file.size > MAX_BACKGROUND_BYTES) {
    backgroundMessage.value = '图片不能超过 5 MB'
    return
  }
  backgroundUploading.value = true
  backgroundMessage.value = '正在上传…'
  try {
    const response = await fetch('/api/appearance/background', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
        'X-CSRF-Token': session.csrf,
      },
      body: file,
    })
    const raw = await response.text()
    let data: unknown = null
    if (raw) {
      try {
        data = JSON.parse(raw)
      } catch {
        data = null
      }
    }
    if (!response.ok) {
      const detail = isRecord(data) && typeof data.detail === 'string' ? data.detail : ''
      throw new Error(
        response.status === 401 ? '登录状态已失效，请重新登录' : detail || '上传失败',
      )
    }
    const url = isRecord(data) && typeof data.url === 'string' ? data.url : ''
    if (!url) throw new Error('上传返回无效')
    theme.setBackground({ kind: 'upload', value: url })
    if (fileInput.value) fileInput.value.value = ''
    backgroundMessage.value = '背景已更新'
  } catch (exc) {
    backgroundMessage.value = errorText(exc, '背景上传失败')
  } finally {
    backgroundUploading.value = false
  }
}

function resetBackground(): void {
  theme.setBackground({
    kind: 'none',
    preset: 'paper',
    value: '',
    scope: theme.background.scope,
  })
  backgroundMessage.value = '已恢复主题默认'
}

function onRadiusChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const raw = input.value.trim()
  if (!raw) {
    theme.setRadius(null)
    return
  }
  const parsed = Number(raw)
  if (!Number.isFinite(parsed)) {
    input.value = ''
    theme.setRadius(null)
    return
  }
  const value = Math.min(24, Math.max(0, Math.round(parsed)))
  input.value = String(value)
  theme.setRadius(value)
}

onMounted(() => {
  theme.load()
  void loadPresets()
})
</script>

<template>
  <section class="settings-page" data-test="settings-page">
    <SectionCard
      title="管理员密码"
      description="保存后所有设备都会退出登录，需要使用新密码重新登录；不影响机器人配置或超级管理员名单。"
      icon="⚿"
    >
      <form class="password-form" novalidate @submit.prevent="submitPassword()">
        <AppField
          id="account-new-password"
          label="新密码"
          :hint="`${PASSWORD_MIN}–${PASSWORD_MAX} 位`"
        >
          <input
            id="account-new-password"
            v-model="newPassword"
            type="password"
            autocomplete="new-password"
            :minlength="PASSWORD_MIN"
            :maxlength="PASSWORD_MAX"
            placeholder="至少 12 位"
            data-test="password-new"
          />
        </AppField>
        <AppField id="account-repeat-password" label="确认新密码">
          <input
            id="account-repeat-password"
            v-model="repeatPassword"
            type="password"
            autocomplete="new-password"
            :minlength="PASSWORD_MIN"
            :maxlength="PASSWORD_MAX"
            placeholder="再次输入密码"
            data-test="password-confirm"
          />
        </AppField>
        <div class="form-actions">
          <AppButton type="submit" variant="primary" :disabled="passwordBusy">
            {{ passwordBusy ? '保存中…' : '修改密码' }}
          </AppButton>
          <span class="hint">保存后会清空所有登录会话。</span>
        </div>
      </form>
      <p v-if="passwordError" class="error" role="alert" data-test="password-error">
        {{ passwordError }}
      </p>
    </SectionCard>

    <SectionCard
      title="外观"
      description="主题、样式与背景只保存在本机浏览器，修改立即生效；其余页面同步。"
      icon="◐"
    >
      <section class="appearance-group" aria-labelledby="appearance-presets">
        <h3 id="appearance-presets">主题预设</h3>
        <div class="preset-save">
          <input
            v-model="presetName"
            type="text"
            maxlength="32"
            placeholder="预设名称"
            aria-label="预设名称"
            data-test="preset-name"
          />
          <label class="check">
            <input v-model="presetOverwrite" type="checkbox" data-test="preset-overwrite" />
            覆盖同名预设
          </label>
          <AppButton :disabled="presetBusy !== ''" data-test="preset-save" @click="savePreset">
            保存为预设
          </AppButton>
          <AppButton :disabled="presetsLoading" @click="loadPresets">刷新</AppButton>
        </div>
        <p v-if="presetsError" class="error" role="alert" data-test="preset-error">
          {{ presetsError }}
        </p>
        <p v-if="presetMessage" class="status-line" role="status" data-test="preset-status">
          {{ presetMessage }}
        </p>
        <div class="preset-list" data-test="preset-list">
          <p v-if="!presetsLoading && !presets.length" class="preset-empty">
            还没有保存任何主题预设
          </p>
          <div v-for="preset in presets" :key="preset.name" class="preset-row" data-test="preset-row">
            <span class="preset-name">{{ preset.name }}</span>
            <span v-if="preset.builtin" class="preset-badge">内置</span>
            <span class="preset-actions">
              <AppButton
                size="sm"
                :disabled="presetBusy !== ''"
                :data-test="`preset-apply-${preset.name}`"
                @click="applyPreset(preset)"
              >
                应用
              </AppButton>
              <AppButton
                v-if="!preset.builtin"
                size="sm"
                variant="danger"
                :disabled="presetBusy !== ''"
                :data-test="`preset-delete-${preset.name}`"
                @click="deletePreset(preset)"
              >
                删除
              </AppButton>
            </span>
          </div>
        </div>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-mode">
        <h3 id="appearance-mode">明暗</h3>
        <div class="option-row" role="group" aria-label="明暗模式">
          <button
            v-for="mode in MODE_OPTIONS"
            :key="mode.value"
            type="button"
            class="btn sm"
            :class="{ primary: theme.mode === mode.value }"
            :aria-pressed="theme.mode === mode.value"
            :data-test="`mode-${mode.value}`"
            @click="theme.setMode(mode.value)"
          >
            {{ mode.label }}
          </button>
        </div>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-skins">
        <h3 id="appearance-skins">主题风格</h3>
        <div class="skin-grid">
          <button
            v-for="skin in theme.skins"
            :key="skin.id"
            type="button"
            class="skin-option"
            :class="{ active: theme.theme === skin.id }"
            :aria-pressed="theme.theme === skin.id"
            :data-test="`skin-${skin.id}`"
            @click="chooseTheme(skin.id)"
          >
            <span
              class="skin-swatch"
              :style="{ background: SKIN_SWATCHES[skin.id] }"
              aria-hidden="true"
            />
            <span>{{ skin.label }}</span>
          </button>
        </div>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-style">
        <h3 id="appearance-style">样式</h3>
        <div class="option-row" role="group" aria-label="样式">
          <button
            v-for="style in STYLE_OPTIONS"
            :key="style.value"
            type="button"
            class="btn sm"
            :class="{ primary: theme.style === style.value }"
            :aria-pressed="theme.style === style.value"
            :data-test="`style-${style.value}`"
            @click="theme.setStyle(style.value)"
          >
            {{ style.label }}
          </button>
        </div>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-background">
        <h3 id="appearance-background">背景</h3>
        <div class="background-grid">
          <AppField id="appearance-background-preset" label="背景预设">
            <Listbox
              :model-value="backgroundSelection"
              :options="BACKGROUND_OPTIONS"
              label="背景预设"
              @update:model-value="chooseBackgroundPreset"
            />
          </AppField>
          <div class="background-current">
            <span>当前：{{ backgroundSummary }}</span>
          </div>
        </div>
        <div class="url-row">
          <AppField id="appearance-background-url" label="图片 URL">
            <input
              id="appearance-background-url"
              v-model="backgroundUrl"
              type="url"
              placeholder="https://…"
              data-test="background-url"
            />
          </AppField>
          <AppButton data-test="background-url-apply" @click="applyBackgroundUrl">应用</AppButton>
        </div>
        <div class="upload-row">
          <input
            ref="fileInput"
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            aria-label="上传背景图片"
            data-test="background-file"
          />
          <AppButton
            :disabled="backgroundUploading"
            data-test="background-upload"
            @click="uploadBackground"
          >
            {{ backgroundUploading ? '上传中…' : '上传' }}
          </AppButton>
          <AppButton data-test="background-reset" @click="resetBackground">清除背景</AppButton>
        </div>
        <div class="option-row" role="group" aria-label="背景范围">
          <button
            type="button"
            class="btn sm"
            :class="{ primary: theme.background.scope === 'hero' }"
            :aria-pressed="theme.background.scope === 'hero'"
            data-test="background-scope-hero"
            @click="theme.setBackground({ scope: 'hero' })"
          >
            仅顶部
          </button>
          <button
            type="button"
            class="btn sm"
            :class="{ primary: theme.background.scope === 'full' }"
            :aria-pressed="theme.background.scope === 'full'"
            data-test="background-scope-full"
            @click="theme.setBackground({ scope: 'full' })"
          >
            全屏
          </button>
        </div>
        <p v-if="backgroundMessage" class="status-line" role="status" data-test="background-status">
          {{ backgroundMessage }}
        </p>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-radius">
        <h3 id="appearance-radius">圆角</h3>
        <div class="radius-row">
          <input
            :value="theme.radius ?? ''"
            type="number"
            min="0"
            max="24"
            step="1"
            placeholder="跟随主题"
            aria-label="圆角"
            data-test="radius-input"
            @change="onRadiusChange"
          />
          <span class="hint">留空跟随主题；输入 0–24 覆盖当前主题与密度的圆角。</span>
        </div>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-sidebar">
        <h3 id="appearance-sidebar">侧边栏布局</h3>
        <div class="option-row" role="group" aria-label="侧边栏布局">
          <button
            v-for="layout in SIDEBAR_OPTIONS"
            :key="layout.value"
            type="button"
            class="btn sm"
            :class="{ primary: theme.sidebarLayout === layout.value }"
            :aria-pressed="theme.sidebarLayout === layout.value"
            :data-test="`sidebar-${layout.value}`"
            @click="theme.setSidebarLayout(layout.value)"
          >
            {{ layout.label }}
          </button>
        </div>
        <p class="hint">
          悬浮与仅分割线布局在 800px 以下自动回退为贴边；圣杯主题固定侧栏，此设置不生效。
        </p>
      </section>

      <section class="appearance-group" aria-labelledby="appearance-icons">
        <h3 id="appearance-icons">图标颜色</h3>
        <div class="option-row" role="group" aria-label="图标颜色">
          <button
            v-for="color in ICON_OPTIONS"
            :key="color.value"
            type="button"
            class="btn sm"
            :class="{ primary: theme.iconColor === color.value }"
            :aria-pressed="theme.iconColor === color.value"
            :data-test="`icon-${color.value}`"
            @click="theme.setIconColor(color.value)"
          >
            {{ color.label }}
          </button>
        </div>
      </section>
    </SectionCard>
  </section>
</template>

<style scoped>
.password-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--gap-grid);
}
.password-form .form-actions {
  grid-column: 1 / -1;
}
.error {
  margin: 10px 0 0;
  color: var(--danger);
  font-size: var(--fs-13);
}
.appearance-group {
  border-top: 1px solid var(--line-faint);
  margin-top: 16px;
  padding-top: 16px;
}
.appearance-group:first-of-type {
  border-top: 0;
  margin-top: 0;
  padding-top: 0;
}
.appearance-group h3 {
  margin: 0 0 8px;
}
.option-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.skin-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.skin-option {
  display: grid;
  gap: 6px;
  padding: 10px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-10);
  background: var(--surface-2);
  color: var(--text-5);
  text-align: left;
  font-size: var(--fs-12);
}
.skin-option.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}
.skin-swatch {
  display: block;
  height: 32px;
  border: 1px solid var(--line-soft);
  border-radius: 7px;
}
.preset-save {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.preset-save input[type='text'],
.preset-save input:not([type]) {
  min-width: 180px;
  min-height: var(--control-h);
  padding: 6px 10px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-9);
  background: var(--surface-3);
  color: var(--ink);
}
.check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-5);
  font-size: var(--fs-13);
}
.preset-list {
  display: grid;
  gap: 6px;
  margin-top: 10px;
}
.preset-empty {
  margin: 0;
  color: var(--text-8);
  font-size: var(--fs-12);
}
.preset-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-9);
  background: var(--surface-2);
}
.preset-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-3);
  font-size: var(--fs-13);
}
.preset-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--nav-active-bg);
  color: var(--accent);
  font-size: var(--fs-10);
}
.preset-actions {
  display: flex;
  gap: 4px;
}
.background-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: var(--gap-grid);
  align-items: end;
}
.background-current {
  color: var(--text-8);
  font-size: var(--fs-12);
  padding-bottom: 10px;
}
.url-row,
.upload-row {
  display: flex;
  gap: 8px;
  align-items: end;
  flex-wrap: wrap;
  margin-top: 10px;
}
.url-row :deep(.field) {
  flex: 1;
  min-width: 220px;
}
.upload-row input[type='file'] {
  flex: 1;
  min-width: 0;
  min-height: var(--control-h);
  font-size: var(--fs-12);
}
.url-row .btn,
.upload-row .btn {
  flex: 0 0 auto;
}
.radius-row {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}
.radius-row input {
  width: 110px;
  min-height: var(--control-h);
  padding: 6px 10px;
  border: 1px solid var(--line-mid);
  border-radius: var(--r-9);
  background: var(--surface-3);
  color: var(--ink);
}
.radius-row .hint,
.appearance-group .hint {
  color: var(--text-8);
  font-size: var(--fs-12);
}
@media (max-width: 800px) {
  .password-form {
    grid-template-columns: 1fr;
  }
  .skin-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .background-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 520px) {
  .skin-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .preset-save input {
    flex: 1;
    min-width: 0;
  }
  .preset-row {
    flex-wrap: wrap;
  }
}
</style>
