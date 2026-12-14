export const V2_ALIASES: Record<string, string> = {
  '#overview': '#/overview',
  '#status': '#/status',
  '#bot-info': '#/bot/info',
  '#persona': '#/bot/persona',
  '#model-pref': '#/bot/model',
  '#master': '#/bot/master',
  '#superusers': '#/bot/superusers',
  '#tokens': '#/bot/tokens',
  '#assistant': '#/assistant',
  '#timeline': '#/timeline',
  '#events': '#/logs',
  '#group': '#/topics',
  '#account': '#/settings',
}

const LEGACY_HASHES: Record<string, true> = {
  '#bilibili': true,
  '#disaster': true,
  '#embedding': true,
  '#epic': true,
  '#game-events': true,
  '#memes': true,
  '#memory': true,
  '#monitor': true,
  '#parser': true,
  '#plugins': true,
  '#renderer': true,
  '#weather': true,
}

export type LegacyTarget =
  | { kind: 'v2'; hash: string }
  | { kind: 'legacy'; href: string }
  | { kind: 'unknown'; hash: string }

export function normalizeLegacyHash(raw: string): LegacyTarget {
  const hash = raw.trim()
  if (!hash) return { kind: 'v2', hash: '#/overview' }
  if (hash.startsWith('#/')) return { kind: 'v2', hash }
  if (V2_ALIASES[hash]) return { kind: 'v2', hash: V2_ALIASES[hash] }
  if (LEGACY_HASHES[hash]) return { kind: 'legacy', href: `/legacy${hash}` }
  return { kind: 'unknown', hash: '#/overview' }
}
