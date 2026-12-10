import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const navigation = JSON.parse(readFileSync(join(root, 'src/navigation.json'), 'utf8'))
const pages = JSON.parse(readFileSync(join(root, 'src/pages.json'), 'utf8'))
const routes = []
const seenIds = new Set()
const seenPaths = new Set()

function add(route) {
  if (seenIds.has(route.id)) throw new Error(`duplicate route id: ${route.id}`)
  if (seenPaths.has(route.path)) throw new Error(`duplicate route path: ${route.path}`)
  seenIds.add(route.id)
  seenPaths.add(route.path)
  routes.push(route)
}

for (const group of navigation.groups) {
  for (const item of group.items) {
    if (item.status === 'legacy') {
      if (!item.legacyHash) throw new Error(`legacy item without hash: ${item.id}`)
      add({
        id: item.route,
        path: `/legacy${item.legacyHash}`,
        title: item.label,
        status: 'legacy',
        legacyHash: item.legacyHash,
        nav: 'primary',
      })
      continue
    }
    const page = pages[item.route]
    if (!page) throw new Error(`navigation item has no page: ${item.route}`)
    add({
      id: item.route,
      path: page.path,
      title: page.title,
      page: page.page,
      status: 'v2',
      nav: page.nav,
    })
  }
}

for (const [id, page] of Object.entries(pages)) {
  if (seenIds.has(id)) continue
  add({
    id,
    path: page.path,
    title: page.title,
    page: page.page,
    status: 'v2',
    nav: page.nav,
  })
}

routes.sort((a, b) => a.id.localeCompare(b.id))
const contract = { version: 1, groups: navigation.groups, routes }
writeFileSync(join(root, 'contract.json'), `${JSON.stringify(contract, null, 2)}\n`, 'utf8')
console.log(`contract.json: ${routes.length} routes`)
