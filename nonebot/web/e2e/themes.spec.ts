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
]

test.beforeEach(async ({ page }) => {
  await mockApi(page)
})

test('all 12 skins keep the overview inside the viewport', async ({ page }) => {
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

test('no uncaught page errors on the main routes', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  for (const path of ['/#/overview', '/#/bot/info', '/#/tools/generate']) {
    await page.goto(path)
    await page.waitForTimeout(50)
  }
  expect(errors).toEqual([])
})
