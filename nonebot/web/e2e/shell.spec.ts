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
]

test.beforeEach(async ({ page }) => {
  await mockApi(page)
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

test('theme picker switches the skin', async ({ page }) => {
  await page.goto('/#/overview')
  await page.getByRole('button', { name: '◐ 主题', exact: true }).click()
  await page.getByRole('button', { name: '暗黑学院' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-skin', 'academia')
})

test('mobile navigation opens and closes with Escape', async ({ page }, testInfo) => {
  test.skip(!testInfo.project.name.startsWith('mobile'), 'mobile only')
  await page.goto('/#/overview')
  const toggle = page.getByRole('button', { name: '打开导航' })
  await expect(toggle).toBeVisible()
  await toggle.click()
  await expect(page.locator('#app-sidebar')).toHaveClass(/open/)
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await page.keyboard.press('Escape')
  await expect(page.locator('#app-sidebar')).not.toHaveClass(/open/)
})

test('switching to a button item applies primary variant', async ({ page }) => {
  await page.goto('/#/overview')
  await page.getByRole('button', { name: '刷新概览' }).click()
  await expect(page.getByText('Bot 今日')).toBeVisible()
})
