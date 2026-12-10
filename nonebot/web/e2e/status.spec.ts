import { expect, test } from '@playwright/test'

const botStatus = {
  bot: { state: 'ready', connected: true, pid: 4321 },
  snowluma: {
    state: 'online',
    injected: true,
    connected: true,
    reason: 'ok',
    detail: '进程已注入并连接',
    base: 'http://127.0.0.1:5099',
  },
  rag: { state: 'online' },
  restart: { running: false, error: '', available: true },
  cache: {
    files: 24,
    bytes: 52_428_800,
    oldest: '2026-12-01 08:00',
    newest: '2026-12-10 09:30',
  },
}

const statusOverview = {
  enabled: true,
  live: {
    cpu: { percent: 23.5, cores: 8, threads: 16, temp: 52, brand: 'Test CPU' },
    memory: { percent: 41.2, used: 6_442_450_944, total: 17_179_869_184 },
    disks: [{ percent: 55.5, mount: '/', used: 100_000_000_000, total: 200_000_000_000 }],
    load: '0.42 / 8 核',
    uptime: 372_300,
  },
  system: {
    hostname: 'status-host',
    os: 'Debian GNU/Linux 12',
    arch: 'x86_64',
    python_version: '3.12.4',
    pid: 4321,
    boot_time: 1_760_000_000,
  },
  events: [
    { id: 1, ts: 1_760_000_100, kind: 'alert', title: 'CPU 使用率偏高', detail: '连续 3 次超过 85%' },
    { id: 2, ts: 1_760_000_200, kind: 'restart', title: '重启完成', detail: '' },
  ],
  host: 'status-host',
  counts: { resources: 100, events: 2 },
}

test('status page renders services and host metrics without page errors', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') {
      return route.fulfill({
        json: {
          version: 'test',
          package_version: 'test',
          build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
          features: {},
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/bot-status') return route.fulfill({ json: botStatus })
    if (path === '/api/status/overview') return route.fulfill({ json: statusOverview })
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/status')

  await expect(page.locator('h1')).toHaveCount(1)
  await expect(page.locator('h1')).toHaveText('运行状态')
  await expect(page.locator('[data-test="status-services"]')).toBeVisible()
  await expect(page.locator('[data-test="status-host"]')).toBeVisible()
  await expect(page.locator('[data-test="status-snowluma"]')).toContainText('已注入')
  await expect(page.locator('[data-test="status-rag"]')).toContainText('在线')
  await expect(page.locator('[data-test="status-cache"]')).toContainText('24 个文件')
  await expect(page.locator('[data-test="host-cpu"]')).toContainText('23.5%')
  await expect(page.locator('[data-test="host-memory"]')).toContainText('41.2%')
  await expect(page.getByRole('button', { name: '重启 Bot' })).toBeVisible()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})
