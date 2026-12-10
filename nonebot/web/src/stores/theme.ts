import { defineStore } from 'pinia'
import { isThemeId, SKINS, SKIN_IDS, type ThemeId } from '../design/skins'

export type Mode = 'light' | 'dark' | 'system'

const LEGACY_KEY = 'qqbot.dashboard.appearance.v1'
const KEY = 'dashboard.theme.v2'
const MODES: Mode[] = ['light', 'dark', 'system']

export function migrateLegacyTheme(raw: unknown): { theme: ThemeId; mode: Mode } {
  const value = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {}
  const candidate = 'theme' in value ? value.theme : value.skin
  return {
    theme: isThemeId(candidate) ? candidate : 'default',
    mode: MODES.includes(value.mode as Mode) ? (value.mode as Mode) : 'system',
  }
}

function resolveMode(mode: Mode): 'light' | 'dark' {
  if (mode !== 'system') return mode
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

type Background = {
  kind: 'none' | 'preset' | 'url' | 'upload'
  preset?: string
  value?: string
  scope?: 'hero' | 'full'
}

const RADIUS_TOKENS = ['--r-8', '--r-9', '--r-10', '--r-11', '--r-12', '--r-20'] as const

function safeBackgroundValue(value: unknown): string {
  const text = String(value ?? '').replace(/[\r\n"\\]/g, '').trim()
  return text ? `url("${text}")` : ''
}

export function applyTheme(state: {
  theme: ThemeId
  mode: Mode
  background?: Background
  radius?: number | null
}): void {
  const resolved = resolveMode(state.mode)
  const root = document.documentElement
  root.dataset.theme = resolved
  root.dataset.skin = state.theme
  root.style.colorScheme = resolved

  const background = state.background
  const kind = background && ['none', 'preset', 'url', 'upload'].includes(background.kind)
    ? background.kind
    : 'none'
  root.dataset.bg = kind
  if (kind === 'preset') {
    root.dataset.bgPreset = background?.preset || 'paper'
  } else {
    delete root.dataset.bgPreset
  }
  root.dataset.bgScope = background?.scope === 'full' ? 'full' : 'hero'
  if (kind === 'url' || kind === 'upload') {
    const image = safeBackgroundValue(background?.value)
    if (image) root.style.setProperty('--app-bg', image)
    else root.style.removeProperty('--app-bg')
  } else {
    root.style.removeProperty('--app-bg')
  }

  const radius = state.radius
  if (typeof radius === 'number' && Number.isFinite(radius)) {
    const value = `${Math.max(0, radius)}px`
    root.style.setProperty('--radius', value)
    for (const token of RADIUS_TOKENS) root.style.setProperty(token, value)
  } else {
    root.style.removeProperty('--radius')
    for (const token of RADIUS_TOKENS) root.style.removeProperty(token)
  }
}

function readJSON(key: string): unknown {
  try {
    const raw = localStorage.getItem(key)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

function readLegacy(): Record<string, unknown> {
  const value = readJSON(LEGACY_KEY)
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

export const useThemeStore = defineStore('theme', {
  state: () => ({
    theme: 'default' as ThemeId,
    mode: 'system' as Mode,
    background: { kind: 'none', preset: 'paper', value: '', scope: 'hero' } as Background,
    radius: null as number | null,
    sidebarLayout: 'docked',
    loaded: false,
  }),
  getters: {
    skins: () => SKINS,
    resolvedMode(state): 'light' | 'dark' {
      return resolveMode(state.mode)
    },
  },
  actions: {
    load() {
      if (this.loaded) return
      const saved = readJSON(KEY)
      const legacy = readLegacy()
      const source = saved && typeof saved === 'object' ? (saved as Record<string, unknown>) : legacy
      const migrated = migrateLegacyTheme(source)
      this.theme = migrated.theme
      this.mode = migrated.mode
      if (source.background && typeof source.background === 'object') {
        this.background = { ...this.background, ...(source.background as typeof this.background) }
      }
      if (source.misc && typeof source.misc === 'object') {
        const misc = source.misc as Record<string, unknown>
        if (typeof misc.radius === 'number') this.radius = misc.radius
        if (typeof misc.sidebarLayout === 'string') this.sidebarLayout = misc.sidebarLayout
      }
      this.loaded = true
      this.apply()
      this.watchSystem()
    },
    watchSystem() {
      window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
        if (this.mode === 'system') this.apply()
      })
    },
    apply() {
      applyTheme({
        theme: this.theme,
        mode: this.mode,
        background: this.background,
        radius: this.radius,
      })
      this.persist()
    },
    persist() {
      try {
        localStorage.setItem(
          KEY,
          JSON.stringify({
            theme: this.theme,
            mode: this.mode,
            background: this.background,
            misc: { radius: this.radius, sidebarLayout: this.sidebarLayout },
          }),
        )
      } catch {
        // localStorage may be unavailable; theme still applies for this page.
      }
    },
    setTheme(theme: ThemeId) {
      if (!isThemeId(theme)) return
      this.theme = theme
      this.apply()
    },
    setMode(mode: Mode) {
      if (!MODES.includes(mode)) return
      this.mode = mode
      this.apply()
    },
    ids(): ThemeId[] {
      return SKIN_IDS
    },
  },
})
