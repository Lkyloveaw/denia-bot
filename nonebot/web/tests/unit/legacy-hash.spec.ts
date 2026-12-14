import { describe, expect, it } from 'vitest'
import { normalizeLegacyHash } from '../../src/router/legacy-hash'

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

  it('maps every old panel hash to its v2 feature', () => {
    const expected: Record<string, string> = {
      '#account': '#/settings',
      '#assistant': '#/assistant',
      '#bilibili': '#/subscriptions',
      '#bot-info': '#/bot/info',
      '#disaster': '#/subscriptions',
      '#embedding': '#/tools/services',
      '#epic': '#/subscriptions',
      '#events': '#/logs',
      '#game-events': '#/subscriptions/game',
      '#group': '#/topics',
      '#master': '#/bot/master',
      '#memes': '#/memes',
      '#memory': '#/memory',
      '#model-pref': '#/bot/model',
      '#monitor': '#/status',
      '#overview': '#/overview',
      '#parser': '#/parsers',
      '#persona': '#/bot/persona',
      '#plugins': '#/tools/plugins',
      '#renderer': '#/tools/services',
      '#status': '#/status',
      '#superusers': '#/bot/superusers',
      '#timeline': '#/timeline',
      '#tokens': '#/bot/tokens',
      '#weather': '#/subscriptions',
    }
    expect(Object.keys(expected)).toHaveLength(25)
    for (const [hash, target] of Object.entries(expected)) {
      expect(normalizeLegacyHash(hash), hash).toEqual({ kind: 'v2', hash: target })
    }
  })

  it('falls back to overview for unknown hashes', () => {
    expect(normalizeLegacyHash('#nope')).toEqual({ kind: 'unknown', hash: '#/overview' })
    expect(normalizeLegacyHash('')).toEqual({ kind: 'v2', hash: '#/overview' })
  })
})
