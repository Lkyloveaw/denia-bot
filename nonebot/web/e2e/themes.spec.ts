import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

const skins = [
  'default',
  'macos',
  'neumorphism',
  'ghibli',
  'watercolor',
  'photo',
  'korean',
  'shader',
  'holy',
  'scandi',
  'liquid',
  'academia',
  'winui',
]

test.beforeEach(async ({ page }) => {
  await mockApi(page)
})

test('all 13 skins keep the overview inside the viewport', async ({ page }) => {
  await page.goto('/#/overview')
  for (const skin of skins) {
    await page.evaluate((id) => {
      document.documentElement.dataset.skin = id
    }, skin)
    await page.waitForTimeout(30)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )
    expect(overflow, `${skin} overflows horizontally`).toBeLessThanOrEqual(0)
  }
})

test('winui skin selects, persists and keeps listbox selection visible', async ({ page }) => {
  await page.goto('/#/overview')
  await page.locator('.head-right').getByRole('button', { name: /主题/ }).click()

  const dialog = page.getByRole('dialog', { name: '主题与外观' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'WinUI 云母' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-skin', 'winui')

  await dialog.getByRole('button', { name: '亮色', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')

  await dialog.getByRole('button', { name: '暗色', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()

  await page.goto('/#/assistant')
  const trigger = page.getByRole('button', { name: '助手工具' })
  await trigger.click()

  const popup = page.getByRole('listbox', { name: '助手工具' })
  await expect(popup).toBeVisible()
  const selected = popup.locator('[role="option"][aria-selected="true"]').first()
  await expect(selected).toBeVisible()
  await expect(selected).toHaveClass(/active/)

  const [focusShadow, selectedBackground] = await Promise.all([
    trigger.evaluate((element) => getComputedStyle(element).boxShadow),
    selected.evaluate((element) => getComputedStyle(element).backgroundColor),
  ])
  expect(focusShadow).not.toBe('none')
  expect(selectedBackground).not.toBe('rgba(0, 0, 0, 0)')

  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-skin', 'winui')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow, 'winui overflows horizontally').toBeLessThanOrEqual(0)
})

test('no uncaught page errors on the main routes', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  for (const path of ['/#/overview', '/#/bot/info', '/#/tools/generate']) {
    await page.goto(path)
    await page.waitForTimeout(50)
  }
  expect(errors).toEqual([])
})
