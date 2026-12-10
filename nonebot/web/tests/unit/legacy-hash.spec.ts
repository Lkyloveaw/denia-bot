import { describe, expect, it } from 'vitest'
import { normalizeLegacyHash } from '../../src/router/legacy-hash'

describe('legacy hash compatibility', () => {
  it('maps old v2 aliases to hash routes', () => {
    expect(normalizeLegacyHash('#persona')).toEqual({ kind: 'v2', hash: '#/bot/persona' })
    expect(normalizeLegacyHash('#bot-info')).toEqual({ kind: 'v2', hash: '#/bot/info' })
    expect(normalizeLegacyHash('#tokens')).toEqual({ kind: 'v2', hash: '#/bot/tokens' })
    expect(normalizeLegacyHash('#events')).toEqual({ kind: 'v2', hash: '#/logs' })
  })

  it('keeps legacy-only pages on /legacy', () => {
    expect(normalizeLegacyHash('#weather')).toEqual({ kind: 'legacy', href: '/legacy#weather' })
    expect(normalizeLegacyHash('#monitor')).toEqual({ kind: 'legacy', href: '/legacy#monitor' })
  })

  it('falls back to overview for unknown hashes', () => {
    expect(normalizeLegacyHash('#nope')).toEqual({ kind: 'unknown', hash: '#/overview' })
    expect(normalizeLegacyHash('')).toEqual({ kind: 'v2', hash: '#/overview' })
  })
})
