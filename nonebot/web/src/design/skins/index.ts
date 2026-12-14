export const SKINS = [
  { id: 'default', label: '默认纸感' },
  { id: 'macos', label: 'macOS 毛玻璃' },
  { id: 'neumorphism', label: '新拟物' },
  { id: 'ghibli', label: '吉卜力' },
  { id: 'watercolor', label: '水彩' },
  { id: 'photo', label: '沉浸摄影' },
  { id: 'korean', label: '韩式极简' },
  { id: 'shader', label: '着色器渐变' },
  { id: 'holy', label: '圣杯布局' },
  { id: 'scandi', label: '北欧极简' },
  { id: 'liquid', label: '液态玻璃' },
  { id: 'academia', label: '暗黑学院' },
  { id: 'winui', label: 'WinUI 云母' },
] as const

export type ThemeId = (typeof SKINS)[number]['id']

export const SKIN_IDS: ThemeId[] = SKINS.map((skin) => skin.id)

export function isThemeId(value: unknown): value is ThemeId {
  return typeof value === 'string' && (SKIN_IDS as string[]).includes(value)
}
