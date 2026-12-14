import { describe, expect, it } from 'vitest'
import { normalizeLegacyHash, type LegacyTarget } from '../../src/router/legacy-hash'

describe('legacy hash compatibility', () => {
  it('maps old v2 aliases to hash routes', () => {
    expect(normalizeLegacyHash('#persona')).toEqual({ kind: 'v2', hash: '#/bot/persona' })
    expect(normalizeLegacyHash('#bot-info')).toEqual({ kind: 'v2', hash: '#/bot/info' })
    expect(normalizeLegacyHash('#tokens')).toEqual({ kind: 'v2', hash: '#/bot/tokens' })
    expect(normalizeLegacyHash('#events')).toEqual({ kind: 'v2', hash: '#/logs' })
  })

  it('maps #group and #account to their v2 pages', () => {
    expect(normalizeLegacyHash('#group')).toEqual({ kind: 'v2', hash: '#/topics' })
    expect(normalizeLegacyHash('#account')).toEqual({ kind: 'v2', hash: '#/settings' })
  })

  it('keeps legacy-only pages on /legacy', () => {
    expect(normalizeLegacyHash('#weather')).toEqual({ kind: 'legacy', href: '/legacy#weather' })
    expect(normalizeLegacyHash('#monitor')).toEqual({ kind: 'legacy', href: '/legacy#monitor' })
  })

  it('routes all 14 legacy dashboard hashes to their expected target', () => {
    const expected: Record<string, LegacyTarget> = {
      '#account': { kind: 'v2', hash: '#/settings' },
      '#group': { kind: 'v2', hash: '#/topics' },
      '#bilibili': { kind: 'legacy', href: '/legacy#bilibili' },
      '#disaster': { kind: 'legacy', href: '/legacy#disaster' },
      '#embedding': { kind: 'legacy', href: '/legacy#embedding' },
      '#epic': { kind: 'legacy', href: '/legacy#epic' },
      '#game-events': { kind: 'legacy', href: '/legacy#game-events' },
      '#memes': { kind: 'legacy', href: '/legacy#memes' },
      '#memory': { kind: 'legacy', href: '/legacy#memory' },
      '#monitor': { kind: 'legacy', href: '/legacy#monitor' },
      '#parser': { kind: 'legacy', href: '/legacy#parser' },
      '#plugins': { kind: 'legacy', href: '/legacy#plugins' },
      '#renderer': { kind: 'legacy', href: '/legacy#renderer' },
      '#weather': { kind: 'legacy', href: '/legacy#weather' },
    }
    expect(Object.keys(expected)).toHaveLength(14)
    for (const [hash, target] of Object.entries(expected)) {
      expect(normalizeLegacyHash(hash), hash).toEqual(target)
    }
  })

  it('falls back to overview for unknown hashes', () => {
    expect(normalizeLegacyHash('#nope')).toEqual({ kind: 'unknown', hash: '#/overview' })
    expect(normalizeLegacyHash('')).toEqual({ kind: 'v2', hash: '#/overview' })
  })
})
