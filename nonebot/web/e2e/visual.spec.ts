import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

test('overview renders at 1440 and is captured for review', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'desktop-1440', 'visual capture is desktop-1440 only')
  await mockApi(page)
  await page.goto('/#/overview')
  await expect(page.getByRole('heading', { level: 1, name: '概览' })).toBeVisible()
  const path = testInfo.outputPath('overview-1440.png')
  await page.screenshot({ path, fullPage: true })
  await testInfo.attach('overview-1440', { path, contentType: 'image/png' })
})
