import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { loadSession } from '../api/session'
import { pages } from '../navigation'
import { useSessionStore } from '../stores/session'
import { normalizeLegacyHash, V2_ALIASES } from './legacy-hash'

const initialHash = normalizeLegacyHash(window.location.hash)
if (initialHash.kind === 'legacy') {
  window.location.replace(initialHash.href)
} else if (initialHash.kind === 'v2' && window.location.hash !== initialHash.hash) {
  window.location.hash = initialHash.hash
}

const modules = import.meta.glob('../pages/**/*.vue')

function componentFor(page: string) {
  const loader = modules[`../${page}`]
  if (!loader) throw new Error(`页面组件不存在: ${page}`)
  return loader
}

const routes: RouteRecordRaw[] = Object.entries(pages).map(([id, page]) => ({
  path: page.path,
  name: id,
  component: componentFor(page.page),
  meta: { title: page.title, pageId: id },
}))

const pagePaths = new Set(Object.values(pages).map((page) => page.path))
const legacyAliasRoutes: RouteRecordRaw[] = Object.entries(V2_ALIASES)
  .filter(([hash]) => !pagePaths.has(`/${hash.slice(1)}`))
  .map(([hash, target]) => ({
    path: `/${hash.slice(1)}`,
    redirect: target.slice(1),
  }))

routes.push(
  { path: '/', redirect: '/overview' },
  { path: '/login', name: 'login', component: () => import('../pages/auth/LoginPage.vue'), meta: { public: true, title: '登录' } },
  { path: '/setup', name: 'setup', component: () => import('../pages/auth/SetupPasswordPage.vue'), meta: { public: true, title: '设置密码' } },
  ...legacyAliasRoutes,
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
)

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(async (to) => {
  const session = useSessionStore()
  if (!session.loaded) {
    try {
      const data = await loadSession()
      session.set(data)
    } catch {
      session.reset()
      session.loaded = true
    }
  }
  if (to.meta.public) {
    if (session.authenticated && !session.mustChange && to.path === '/login') return '/overview'
    return true
  }
  if (!session.authenticated) return { path: '/login', query: { next: to.fullPath } }
  if (session.mustChange) return '/setup'
  return true
})

export default router
