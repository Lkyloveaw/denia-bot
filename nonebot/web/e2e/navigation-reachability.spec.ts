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

const v2PrimaryLinks = [
  {
    name: /群话题/,
    href: '#/topics',
    url: /\/#\/topics$/,
    title: '群话题',
    testId: 'topics-page',
  },
  {
    name: /安全与外观/,
    href: '#/settings',
    url: /\/#\/settings$/,
    title: '安全与外观',
    testId: 'settings-page',
  },
]

test('legacy #group and #account bookmarks land on the v2 pages', async ({ page }) => {
  await page.goto('/#group')
  await expect(page).toHaveURL(/\/#\/topics$/)
  await expect(page.locator('h1')).toHaveText('群话题')

  await page.goto('/#account')
  await expect(page).toHaveURL(/\/#\/settings$/)
  await expect(page.locator('h1')).toHaveText('安全与外观')
})

for (const link of v2PrimaryLinks) {
  test(`${link.title} nav entry opens the v2 page`, async ({ page }, testInfo) => {
    await page.goto('/#/overview')
    if (testInfo.project.name.startsWith('mobile')) {
      await page.getByRole('button', { name: '打开导航' }).click()
    }
    const entry = page.getByRole('link', { name: link.name })
    await expect(entry).toHaveAttribute('href', link.href)
    await entry.click()
    await expect(page).toHaveURL(link.url)
    await expect(page.locator('h1')).toHaveText(link.title)
    await expect(page.locator(`[data-test="${link.testId}"]`)).toBeVisible()
  })
}

for (const link of botLinks) {
  test(`bot info settings entry reaches ${link.title}`, async ({ page }) => {
    await page.goto('/#/bot/info')
    await page.locator(`[data-test="${link.testId}"]`).click()
    await expect(page).toHaveURL(new RegExp(`${link.hash}$`))
    await expect(page.locator('h1')).toHaveText(link.title)
    await expect(page.locator('h2', { hasText: link.title }).first()).toBeVisible()
  })
}
