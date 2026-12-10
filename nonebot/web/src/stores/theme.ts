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

export function applyTheme(state: { theme: ThemeId; mode: Mode }): void {
  const resolved = resolveMode(state.mode)
  document.documentElement.dataset.theme = resolved
  document.documentElement.dataset.skin = state.theme
  document.documentElement.style.colorScheme = resolved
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
    background: { kind: 'none', preset: 'paper', value: '', scope: 'hero' },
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
      applyTheme({ theme: this.theme, mode: this.mode })
      if (this.radius !== null) {
        document.documentElement.style.setProperty('--radius', `${this.radius}px`)
      }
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
