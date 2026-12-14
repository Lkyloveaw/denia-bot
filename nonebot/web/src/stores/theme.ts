import { defineStore } from 'pinia'
import { isThemeId, SKINS, SKIN_IDS, type ThemeId } from '../design/skins'

export type Mode = 'light' | 'dark' | 'system'
export type Style = 'comfortable' | 'compact' | 'large'
export type SidebarLayout = 'docked' | 'floating' | 'line'
export type IconColor = 'colored' | 'white' | 'black'

const LEGACY_KEY = 'qqbot.dashboard.appearance.v1'
const KEY = 'dashboard.theme.v2'
const MODES: Mode[] = ['light', 'dark', 'system']
export const STYLES: Style[] = ['comfortable', 'compact', 'large']
export const SIDEBAR_LAYOUTS: SidebarLayout[] = ['docked', 'floating', 'line']
export const ICON_COLORS: IconColor[] = ['colored', 'white', 'black']
const BG_KINDS = ['none', 'preset', 'url', 'upload'] as const
const BG_PRESETS = ['paper', 'dawn', 'forest', 'night', 'grid'] as const
const BG_URL = /^(https?:\/\/|\/api\/appearance\/background\/)/

export type BackgroundKind = (typeof BG_KINDS)[number]
export type BackgroundPreset = (typeof BG_PRESETS)[number]
export type Background = {
  kind: BackgroundKind
  preset: BackgroundPreset
  value: string
  scope: 'hero' | 'full'
}

export type AppearanceState = {
  theme: ThemeId
  mode: Mode
  style: Style
  background: Background
  radius: number | null
  sidebarLayout: SidebarLayout
  iconColor: IconColor
}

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

const RADIUS_TOKENS = ['--r-8', '--r-9', '--r-10', '--r-11', '--r-12', '--r-20'] as const

function safeBackgroundValue(value: unknown): string {
  const text = String(value ?? '').replace(/[\r\n"\\]/g, '').trim()
  return text ? `url("${text}")` : ''
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

function pick<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : fallback
}

export function normalizeRadius(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isInteger(number) && number >= 0 && number <= 24 ? number : null
}

export function normalizeBackground(raw: unknown): Background {
  const value = record(raw)
  const kind = pick(value.kind, BG_KINDS, 'none')
  const background: Background = {
    kind,
    preset: pick(value.preset, BG_PRESETS, 'paper'),
    value: typeof value.value === 'string' ? value.value : '',
    scope: value.scope === 'full' ? 'full' : 'hero',
  }
  if (
    (background.kind === 'url' || background.kind === 'upload') &&
    (!BG_URL.test(background.value) || /["\\\r\n]/.test(background.value))
  ) {
    background.kind = 'none'
    background.value = ''
  }
  return background
}

export function normalizeAppearance(raw: unknown): AppearanceState {
  const value = record(raw)
  const migrated = migrateLegacyTheme(value)
  const misc = record(value.misc)
  return {
    theme: migrated.theme,
    mode: migrated.mode,
    style: pick(value.style, STYLES, 'comfortable'),
    background: normalizeBackground(value.background),
    radius: normalizeRadius(misc.radius),
    sidebarLayout: pick(misc.sidebarLayout, SIDEBAR_LAYOUTS, 'docked'),
    iconColor: pick(misc.iconColor, ICON_COLORS, 'colored'),
  }
}

export function applyTheme(state: {
  theme: ThemeId
  mode: Mode
  style?: Style
  background?: Partial<Background>
  radius?: number | null
  sidebarLayout?: SidebarLayout
  iconColor?: IconColor
}): void {
  const resolved = resolveMode(state.mode)
  const root = document.documentElement
  root.dataset.theme = resolved
  root.dataset.themeMode = state.mode
  root.dataset.skin = state.theme
  root.dataset.style = pick(state.style, STYLES, 'comfortable')
  root.dataset.sidebarLayout = pick(state.sidebarLayout, SIDEBAR_LAYOUTS, 'docked')
  root.dataset.iconColor = pick(state.iconColor, ICON_COLORS, 'colored')
  root.style.colorScheme = resolved

  const background = state.background
  const kind = pick(background?.kind, BG_KINDS, 'none')
  root.dataset.bg = kind
  if (kind === 'preset') {
    root.dataset.bgPreset = pick(background?.preset, BG_PRESETS, 'paper')
  } else {
    delete root.dataset.bgPreset
  }
  root.dataset.bgScope = background?.scope === 'full' ? 'full' : 'hero'
  if ((kind === 'url' || kind === 'upload') && background) {
    const image = safeBackgroundValue(background.value)
    if (image) root.style.setProperty('--app-bg', image)
    else root.style.removeProperty('--app-bg')
  } else {
    root.style.removeProperty('--app-bg')
  }

  const radius = normalizeRadius(state.radius)
  if (radius !== null) {
    const value = `${radius}px`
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

export const useThemeStore = defineStore('theme', {
  state: () => ({
    theme: 'default' as ThemeId,
    mode: 'system' as Mode,
    style: 'comfortable' as Style,
    background: {
      kind: 'none',
      preset: 'paper',
      value: '',
      scope: 'hero',
    } as Background,
    radius: null as number | null,
    sidebarLayout: 'docked' as SidebarLayout,
    iconColor: 'colored' as IconColor,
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
      const modern = record(readJSON(KEY))
      const legacy = record(readJSON(LEGACY_KEY))
      // The v2 snapshot wins; legacy fills only fields the v2 key does not
      // have yet (style and the newer misc switches, or a whole v2 key absent
      // because the user has never opened the SPA before).
      const merged = normalizeAppearance({
        ...legacy,
        ...modern,
        theme: modern.theme ?? modern.skin ?? legacy.theme ?? legacy.skin,
        mode: modern.mode ?? legacy.mode,
        style: modern.style ?? legacy.style,
        background: {
          ...record(legacy.background),
          ...record(modern.background),
        },
        misc: {
          ...record(legacy.misc),
          ...record(modern.misc),
        },
      })
      this.theme = merged.theme
      this.mode = merged.mode
      this.style = merged.style
      this.background = merged.background
      this.radius = merged.radius
      this.sidebarLayout = merged.sidebarLayout
      this.iconColor = merged.iconColor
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
        style: this.style,
        background: this.background,
        radius: this.radius,
        sidebarLayout: this.sidebarLayout,
        iconColor: this.iconColor,
      })
      this.persist()
    },
    persist() {
      const misc = {
        radius: this.radius,
        sidebarLayout: this.sidebarLayout,
        iconColor: this.iconColor,
      }
      try {
        localStorage.setItem(
          KEY,
          JSON.stringify({
            theme: this.theme,
            mode: this.mode,
            style: this.style,
            background: this.background,
            misc,
          }),
        )
        // /legacy still reads the old key; keep both snapshots in sync until
        // the remaining legacy hashes are migrated.
        localStorage.setItem(
          LEGACY_KEY,
          JSON.stringify({
            mode: this.mode,
            skin: this.theme,
            style: this.style,
            background: this.background,
            misc,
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
    setStyle(style: Style) {
      if (!STYLES.includes(style)) return
      this.style = style
      this.apply()
    },
    setSidebarLayout(layout: SidebarLayout) {
      if (!SIDEBAR_LAYOUTS.includes(layout)) return
      this.sidebarLayout = layout
      this.apply()
    },
    setIconColor(color: IconColor) {
      if (!ICON_COLORS.includes(color)) return
      this.iconColor = color
      this.apply()
    },
    setRadius(value: number | null) {
      this.radius = normalizeRadius(value)
      this.apply()
    },
    setBackground(patch: Partial<Background>) {
      this.background = normalizeBackground({ ...this.background, ...patch })
      this.apply()
    },
    applyPreset(config: unknown) {
      const next = normalizeAppearance(config)
      this.theme = next.theme
      this.mode = next.mode
      this.style = next.style
      this.background = next.background
      this.radius = next.radius
      this.sidebarLayout = next.sidebarLayout
      this.iconColor = next.iconColor
      this.apply()
    },
    ids(): ThemeId[] {
      return SKIN_IDS
    },
  },
})
