import navigation from './navigation.json'
import pagesData from './pages.json'

export type NavItem = {
  id: string
  label: string
  icon: string
  route: string
  status: 'v2' | 'legacy' | 'new'
  legacyHash?: string
  keywords?: string[]
}

export type NavGroup = {
  id: string
  label: string
  items: NavItem[]
}

export type PageDef = {
  page: string
  path: string
  title: string
  nav: 'primary' | 'secondary'
}

export type Navigation = {
  version: number
  groups: NavGroup[]
}

export type Pages = Record<string, PageDef>

export const navigationData = navigation as Navigation
export const pages = pagesData as Pages
export const groups = navigationData.groups

export function allItems(): NavItem[] {
  return groups.flatMap((group) => group.items)
}

export function hrefFor(item: NavItem): string {
  if (item.status === 'legacy' && item.legacyHash) return `/legacy${item.legacyHash}`
  return pages[item.route]?.path ?? '/overview'
}

export function pageFor(item: NavItem): PageDef | undefined {
  return pages[item.route]
}
