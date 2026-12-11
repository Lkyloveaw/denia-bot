import { expect, test } from '@playwright/test'
import { mockApi } from './support/mock-api'

const botLinks = [
  { testId: 'bot-link-persona', hash: '#/bot/persona', title: '人格模板' },
  { testId: 'bot-link-model', hash: '#/bot/model', title: '模型设置' },
  { testId: 'bot-link-master', hash: '#/bot/master', title: '主人识别' },
  { testId: 'bot-link-superusers', hash: '#/bot/superusers', title: '超级管理员' },
  { testId: 'bot-link-tokens', hash: '#/bot/tokens', title: 'Token 消耗' },
]

test.beforeEach(async ({ page }) => {
  await mockApi(page)
})

test('群话题 nav entry opens the legacy group topics anchor', async ({ page }, testInfo) => {
  await page.goto('/#/overview')
  if (testInfo.project.name.startsWith('mobile')) {
    await page.getByRole('button', { name: '打开导航' }).click()
  }
  const link = page.getByRole('link', { name: /群话题/ })
  await expect(link).toHaveAttribute('href', '/legacy#group')
  await link.click()
  await expect(page).toHaveURL(/\/legacy#group$/)
  await expect(page.locator('.legacy-banner')).toBeVisible()
})

for (const link of botLinks) {
  test(`bot info settings entry reaches ${link.title}`, async ({ page }) => {
    await page.goto('/#/bot/info')
    await page.locator(`[data-test="${link.testId}"]`).click()
    await expect(page).toHaveURL(new RegExp(`${link.hash}$`))
    await expect(page.locator('h1')).toHaveText(link.title)
    await expect(page.locator('h2', { hasText: link.title }).first()).toBeVisible()
  })
}
