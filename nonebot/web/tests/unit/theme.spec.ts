import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { SKINS } from '../../src/design/skins'
import { migrateLegacyTheme } from '../../src/stores/theme'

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
})
