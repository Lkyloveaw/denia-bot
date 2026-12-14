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

test('overview shows task, subscription, alert, latency and rate metrics', async ({ page }) => {
  await page.goto('/#/overview')
  await expect(page.locator('[data-test="kpi-tasks-pending"] b')).toHaveText('3')
  await expect(page.locator('[data-test="kpi-tasks-running"] b')).toHaveText('1')
  await expect(page.locator('[data-test="kpi-subscriptions-due"] b')).toHaveText('2')
  await expect(page.locator('[data-test="kpi-alerts"] b')).toHaveText('1')
  await expect(page.locator('[data-test="server-p95"] strong')).toHaveText('1200 ms')
  await expect(page.locator('[data-test="server-p95"] small')).toContainText('近 24 小时')
  await expect(page.locator('[data-test="server-rate"] strong')).toHaveText('9.0 条/分')
  await expect(page.locator('[data-test="server-rate"] small')).toContainText('收 6.0 / 发 3.0')
})

test('overview shows unavailable samples instead of fabricated zeros', async ({ page }) => {
  await page.route('**/api/overview*', (route) =>
    route.fulfill({
      json: {
        generated_at: 1760000000,
        cache_ttl: 5,
        bot: { ok: true, connected: true, pid: 1, uptime: 3600, version: 'test', started_at: 0 },
        today: {
          ok: true,
          error: null,
          messages: 1,
          replies: 1,
          tokens: 10,
          tasks_pending: null,
          tasks_running: null,
          subscriptions_due: null,
          alerts: null,
        },
        recent: [],
        server: { ok: true, enabled: true, cpu: 12.3, memory: 55, disk: 61, llm: null, rate: null },
        errors: ['tasks_unavailable', 'subscriptions_unavailable', 'alerts_unavailable'],
      },
    }),
  )
  await page.goto('/#/overview')
  await expect(page.locator('[data-test="kpi-tasks-pending"] b')).toHaveText('—')
  await expect(page.locator('[data-test="kpi-tasks-pending"] small')).toHaveText('任务库不可用')
  await expect(page.locator('[data-test="kpi-tasks-running"] b')).toHaveText('—')
  await expect(page.locator('[data-test="kpi-subscriptions-due"] b')).toHaveText('—')
  await expect(page.locator('[data-test="kpi-subscriptions-due"] small')).toHaveText('订阅源不可用')
  await expect(page.locator('[data-test="kpi-alerts"] b')).toHaveText('—')
  await expect(page.locator('[data-test="kpi-alerts"] small')).toHaveText('告警库不可用')
  await expect(page.locator('[data-test="server-p95"] strong')).toHaveText('—')
  await expect(page.locator('[data-test="server-p95"] small')).toHaveText('暂无样本')
  await expect(page.locator('[data-test="server-rate"] strong')).toHaveText('—')
  await expect(page.locator('[data-test="server-rate"] small')).toHaveText('等两次采样')
})
