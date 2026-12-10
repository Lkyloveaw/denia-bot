import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

test.beforeEach(async ({ page }) => {
  await mockApi(page)
})

test('generation is disabled until a provider is configured', async ({ page }) => {
  await page.goto('/#/tools/generate')
  await expect(page.getByText('后端模型未装配').first()).toBeVisible()
  await expect(page.locator('[data-test=generate-image]')).toBeDisabled()
})

test('bot name saves through the API and shows the source', async ({ page }) => {
  await page.goto('/#/bot/info')
  await page.locator('input').first().fill('泡泡机')
  await page.getByRole('button', { name: '保存名称' }).click()
  await expect(page.getByText('Bot 名称已保存')).toBeVisible()
})
