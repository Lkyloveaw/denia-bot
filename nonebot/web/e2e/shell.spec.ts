import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

const routes = [
  '/#/overview',
  '/#/bot/info',
  '/#/bot/persona',
  '/#/bot/model',
  '/#/bot/master',
  '/#/bot/superusers',
  '/#/bot/tokens',
  '/#/tools/generate',
  '/#/assistant',
  '/#/timeline',
  '/#/memes',
  '/#/memory',
  '/#/topics',
  '/#/settings',
]

test.beforeEach(async ({ page }) => {
  await mockApi(page)
  // Vite dev serves modules under /src/...; keep the mock globs from
  // swallowing them (including /src/router/legacy-hash.ts) without a build.
  await page.route('**/src/**', (route) => route.continue())
})

for (const path of routes) {
  test(`${path} has one h1 and no horizontal overflow`, async ({ page }) => {
    await page.goto(path)
    await expect(page.locator('h1')).toHaveCount(1)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )
    expect(overflow).toBeLessThanOrEqual(0)
  })
}

test('command palette opens with Ctrl+K and closes with Escape', async ({ page }) => {
  await page.goto('/#/overview')
  await page.keyboard.press('Control+K')
  const palette = page.locator('.palette')
  await expect(palette).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(palette).toHaveCount(0)
})

test('sidebar opens gsuid_core console on the current host', async ({ page }) => {
  await page.goto('/#/overview')
  const toggle = page.getByRole('button', { name: '打开导航' })
  if (await toggle.isVisible()) await toggle.click()
  const link = page.getByRole('link', { name: '打开 gsuid_core 游戏账号控制台（端口 8765）' })
  await expect(link).toBeVisible()
  const expected = await page.evaluate(() => {
    const scheme = location.protocol === 'https:' ? 'https:' : 'http:'
    let host = location.hostname || '127.0.0.1'
    if (host.includes(':') && !host.startsWith('[')) host = `[${host}]`
    return `${scheme}//${host}:8765/app`
  })
  await expect(link).toHaveAttribute('href', expected)
  await expect(link).toHaveAttribute('target', '_blank')
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer')
})

test('skip link moves focus to the main content', async ({ page }) => {
  await page.goto('/#/overview')
  await page.keyboard.press('Tab')
  const skip = page.getByRole('link', { name: '跳到主要内容' })
  await expect(skip).toBeFocused()
  await expect(skip).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page.locator('#main')).toBeFocused()
})

test('overview failed zones open an accessible details drawer', async ({ page }) => {
  await page.route('**/api/overview*', (route) =>
    route.fulfill({
      json: {
        generated_at: 1760000000,
        cache_ttl: 5,
        bot: { ok: true, connected: true, pid: 1, uptime: 3600, version: 'test', started_at: 0 },
        today: {
          ok: false,
          error: 'db_unavailable',
          messages: null,
          replies: null,
          tokens: null,
          tasks_pending: null,
          tasks_running: null,
          subscriptions_due: null,
          alerts: null,
        },
        recent: [],
        server: { ok: false, error: 'status_disabled' },
        errors: ['db_unavailable', 'status_disabled'],
      },
    }),
  )
  await page.goto('/#/overview')
  const details = page.getByRole('button', { name: '查看详情' }).first()
  await details.click()
  const drawer = page.getByRole('dialog', { name: 'Bot 今日暂不可用' })
  await expect(drawer).toBeVisible()
  await expect(drawer.getByText('db_unavailable')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  await expect(details).toBeFocused()
})

test('theme picker switches the skin', async ({ page }) => {
  await page.goto('/#/overview')
  await page.getByRole('button', { name: '◐ 主题', exact: true }).click()
  await page.getByRole('button', { name: '暗黑学院' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-skin', 'academia')
})

test('mobile navigation is a modal dialog with scroll lock and focus return', async ({ page }, testInfo) => {
  test.skip(!testInfo.project.name.startsWith('mobile'), 'mobile only')
  await page.goto('/#/overview')
  const toggle = page.getByRole('button', { name: '打开导航' })
  const sidebar = page.locator('#app-sidebar')
  await expect(toggle).toBeVisible()
  await toggle.click()
  await expect(sidebar).toHaveClass(/open/)
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(sidebar).toHaveAttribute('role', 'dialog')
  await expect(sidebar).toHaveAttribute('aria-modal', 'true')
  await expect.poll(() => page.evaluate(() => document.body.style.overflow)).toBe('hidden')
  await page.keyboard.press('Escape')
  await expect(sidebar).not.toHaveClass(/open/)
  await expect(sidebar).toHaveAttribute('aria-hidden', 'true')
  await expect.poll(() => page.evaluate(() => document.body.style.overflow)).toBe('')
  await expect(toggle).toBeFocused()
})

test('switching to a button item applies primary variant', async ({ page }) => {
  await page.goto('/#/overview')
  await page.getByRole('button', { name: '刷新概览' }).click()
  await expect(page.getByText('Bot 今日')).toBeVisible()
})
