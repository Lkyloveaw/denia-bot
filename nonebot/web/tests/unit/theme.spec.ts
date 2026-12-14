import { beforeEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { createPinia, setActivePinia } from 'pinia'
import { SKINS } from '../../src/design/skins'
import {
  applyTheme,
  migrateLegacyTheme,
  normalizeAppearance,
  useThemeStore,
} from '../../src/stores/theme'

const skins = [
  'default',
  'macos',
  'neumorphism',
  'ghibli',
  'watercolor',
  'photo',
  'korean',
  'shader',
  'holy',
  'scandi',
  'liquid',
  'academia',
] as const

describe('theme contract', () => {
  it('has all 12 skins with required tokens in light and dark', () => {
    const required = JSON.parse(readFileSync('src/design/theme-contract.json', 'utf8')) as string[]
    expect(SKINS.map((skin) => skin.id)).toEqual([...skins])
    for (const skin of skins) {
      const css = readFileSync(`src/design/skins/${skin}.css`, 'utf8')
      expect(css, `${skin} missing data-skin selector`).toContain(`[data-skin="${skin}"]`)
      expect(css, `${skin} missing dark selector`).toContain(`[data-skin="${skin}"][data-theme="dark"]`)
      expect(css, `${skin} has an unclosed declaration`).not.toMatch(
        /--[a-z0-9-]+:[^;{}\n]+[\r\n]+\s*--/,
      )
      for (const token of required) {
        expect(css, `${skin} missing ${token}`).toContain(`${token}:`)
      }
    }
  })

  it('keeps legacy skin identity and mode', () => {
    expect(migrateLegacyTheme({ skin: 'holy', mode: 'dark' })).toEqual({ theme: 'holy', mode: 'dark' })
    expect(migrateLegacyTheme({ theme: 'academia', mode: 'light' })).toEqual({ theme: 'academia', mode: 'light' })
    expect(migrateLegacyTheme({ skin: 'liquid', mode: 'light' })).toEqual({ theme: 'liquid', mode: 'light' })
    expect(migrateLegacyTheme({ skin: 'unknown-theme' }).theme).toBe('default')
    expect(migrateLegacyTheme({ skin: 'unknown-theme', mode: 'dark' })).toEqual({ theme: 'default', mode: 'dark' })
    expect(migrateLegacyTheme(null)).toEqual({ theme: 'default', mode: 'system' })
  })

  it('keeps body and hint text at or above the minimum sizes', () => {
    const css = readFileSync('src/design/typography.css', 'utf8')
    expect(css).toContain('--fs-base: 15px')
    expect(css).toContain('--fs-hint: 13px')
    expect(css).toContain('--fs-min: 12px')
    expect(css).toContain('.text-hint')
    expect(css).not.toMatch(/--fs-(?:base|hint|min):\s*(?:[0-9]|1[01])px/)
  })

  it('applies background and radius tokens and sanitizes background URLs', () => {
    applyTheme({
      theme: 'default',
      mode: 'light',
      background: { kind: 'preset', preset: 'night', scope: 'hero' },
      radius: 12,
    })
    const root = document.documentElement
    expect(root.dataset.bg).toBe('preset')
    expect(root.dataset.bgPreset).toBe('night')
    expect(root.dataset.bgScope).toBe('hero')
    expect(root.dataset.themeMode).toBe('light')
    expect(root.dataset.style).toBe('comfortable')
    expect(root.dataset.sidebarLayout).toBe('docked')
    expect(root.dataset.iconColor).toBe('colored')
    expect(root.style.getPropertyValue('--r-12')).toBe('12px')

    applyTheme({
      theme: 'default',
      mode: 'light',
      background: { kind: 'url', value: 'https://example.test/a.png"\\\n', scope: 'full' },
      radius: null,
    })
    expect(root.dataset.bg).toBe('url')
    expect(root.dataset.bgScope).toBe('full')
    expect(root.style.getPropertyValue('--app-bg')).toBe('url("https://example.test/a.png")')
    expect(root.style.getPropertyValue('--r-12')).toBe('')
  })

  it('applies density, sidebar and icon colour datasets', () => {
    applyTheme({
      theme: 'default',
      mode: 'dark',
      style: 'compact',
      sidebarLayout: 'floating',
      iconColor: 'white',
    })
    const root = document.documentElement
    expect(root.dataset.theme).toBe('dark')
    expect(root.dataset.style).toBe('compact')
    expect(root.dataset.sidebarLayout).toBe('floating')
    expect(root.dataset.iconColor).toBe('white')
  })
})

describe('theme store appearance persistence', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('persists the v2 snapshot and dual-writes the legacy key', () => {
    const store = useThemeStore()
    store.load()
    store.setTheme('academia')
    store.setStyle('large')
    store.setSidebarLayout('line')
    store.setIconColor('black')
    store.setRadius(18)
    store.setBackground({ kind: 'preset', preset: 'forest', scope: 'full' })

    const modern = JSON.parse(localStorage.getItem('dashboard.theme.v2') ?? '{}')
    expect(modern).toMatchObject({
      theme: 'academia',
      style: 'large',
      background: { kind: 'preset', preset: 'forest', value: '', scope: 'full' },
      misc: { radius: 18, sidebarLayout: 'line', iconColor: 'black' },
    })
    const legacy = JSON.parse(localStorage.getItem('qqbot.dashboard.appearance.v1') ?? '{}')
    expect(legacy).toMatchObject({
      skin: 'academia',
      style: 'large',
      background: { kind: 'preset', preset: 'forest', value: '', scope: 'full' },
      misc: { radius: 18, sidebarLayout: 'line', iconColor: 'black' },
    })

    const root = document.documentElement
    expect(root.dataset.style).toBe('large')
    expect(root.dataset.sidebarLayout).toBe('line')
    expect(root.dataset.iconColor).toBe('black')
    expect(root.style.getPropertyValue('--r-12')).toBe('18px')
  })

  it('merges legacy style and misc when the v2 snapshot lacks them', () => {
    localStorage.setItem(
      'dashboard.theme.v2',
      JSON.stringify({ theme: 'korean', mode: 'light' }),
    )
    localStorage.setItem(
      'qqbot.dashboard.appearance.v1',
      JSON.stringify({
        mode: 'dark',
        skin: 'holy',
        style: 'compact',
        background: { kind: 'preset', preset: 'dawn', value: '', scope: 'full' },
        misc: { radius: 6, sidebarLayout: 'floating', iconColor: 'white' },
      }),
    )
    const store = useThemeStore()
    store.load()

    expect(store.theme).toBe('korean')
    expect(store.mode).toBe('light')
    expect(store.style).toBe('compact')
    expect(store.background).toEqual({
      kind: 'preset',
      preset: 'dawn',
      value: '',
      scope: 'full',
    })
    expect(store.radius).toBe(6)
    expect(store.sidebarLayout).toBe('floating')
    expect(store.iconColor).toBe('white')
    expect(document.documentElement.dataset.sidebarLayout).toBe('floating')
    expect(document.documentElement.dataset.iconColor).toBe('white')
  })

  it('drops unsafe background values and keeps panel uploads', () => {
    expect(
      normalizeAppearance({ background: { kind: 'url', value: 'javascript:alert(1)' } })
        .background.kind,
    ).toBe('none')
    expect(
      normalizeAppearance({
        background: {
          kind: 'upload',
          value: '/api/appearance/background/1700000000-0123abcd.png',
        },
      }).background.kind,
    ).toBe('upload')
  })
})
