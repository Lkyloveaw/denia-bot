import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

const pages = [
  ['/#/tools/reminders', '[data-test=reminders-page]'],
  ['/#/tools/schedule', '[data-test=schedule-page]'],
  ['/#/tools/briefings', '[data-test=briefings-page]'],
] as const

for (const [path, marker] of pages) {
  test(`${path} renders T5 tools page`, async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (error) => errors.push(error.message))
    await mockApi(page)
    await page.goto(path)
    await expect(page.locator(marker)).toBeVisible()
    await expect(page.locator('h1')).toHaveCount(1)
    expect(errors).toEqual([])
  })
}

test('generation page links to the T5 tools pages', async ({ page }) => {
  await mockApi(page)
  await page.goto('/#/tools/generate')
  for (const name of ['tools.reminders', 'tools.schedule', 'tools.briefings']) {
    await expect(page.locator(`a[href="#/${name.replace('.', '/')}"]`)).toHaveCount(1)
  }
})
