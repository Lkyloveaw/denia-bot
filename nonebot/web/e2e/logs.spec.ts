import { expect, test } from '@playwright/test'

const logSources = [
  { name: 'nonebot.log', label: '最新运行日志', available: true, path: 'nonebot/logs/2026-12-10.log' },
  { name: 'nonebot.out.log', label: '标准输出', available: true, path: 'logs/nonebot.out.log' },
  { name: 'nonebot.err.log', label: '错误输出', available: false, path: 'logs/nonebot.err.log' },
]

const logs = {
  name: 'nonebot.log',
  label: '最新运行日志',
  path: 'nonebot/logs/2026-12-10.log',
  available: true,
  lines: [
    '2026-12-10 10:00:00 [INFO] bot ready',
    '2026-12-10 10:00:01 [INFO] heartbeat ok',
  ],
  size: 128,
  modified: '2026-12-10 10:00:01',
  truncated: false,
  sources: logSources,
}

const conversations = {
  available: true,
  reason: null,
  items: [
    {
      id: 42,
      time: '2026-12-10 10:01:00',
      userid: '10001',
      groupid: '20002',
      message: '早上好',
      respond: '早上好呀',
      profile: 'default',
      scope: 'group',
    },
  ],
  next_before: '2026-12-10 10:01:00|41',
  profiles: ['default', 'work'],
  limit: 50,
}

const update = {
  version: '9.9.9',
  restart_available: true,
  available: true,
  branch: 'main',
  head: 'abcdef1234567890',
  short: 'abcdef1',
  upstream: 'origin/main',
  dirty: false,
  ahead: 0,
  behind: 2,
  changed: ['nonebot/dashboard.py', 'nonebot/web/src/pages/ops/LogsPage.vue'],
  commits: ['abc123 修复日志过滤', 'def456 增加更新状态'],
  requirements_changed: false,
  migration_changed: false,
  supervisor: {
    status: 'rolled_back',
    failed_phase: 'install',
    rolled_back: true,
    error: { code: 'INSTALL_FAILED', message: '依赖安装失败' },
  },
}

test('logs page renders runtime, conversation and update tabs without page errors', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  let streamRequests = 0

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
    if (path === '/api/logs/stream') {
      streamRequests += 1
      return route.fulfill({
        status: 200,
        headers: {
          'content-type': 'text/event-stream',
          'cache-control': 'no-store',
        },
        body: 'event: line\ndata: {"line":"2026-12-10 10:00:02 [INFO] stream line"}\n\n',
      })
    }
    if (path === '/api/logs') return route.fulfill({ json: logs })
    if (path === '/api/conversations') return route.fulfill({ json: conversations })
    if (path === '/api/update') return route.fulfill({ json: update })
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/logs')

  await expect(page.locator('h1')).toHaveCount(1)
  await expect(page.locator('h1')).toHaveText('日志与更新')
  await expect(page.getByRole('tab', { name: '运行日志' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await expect(page.locator('[data-test="logs-runtime"]')).toBeVisible()
  await expect(page.locator('[data-test="log-line"]').first()).toContainText('bot ready')
  await expect.poll(() => streamRequests).toBeGreaterThan(0)

  await page.getByRole('tab', { name: '沟通日志' }).click()
  await expect(page.getByRole('tab', { name: '沟通日志' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await expect(page.locator('[data-test="conversation-row"]')).toHaveCount(1)
  await expect(page.locator('[data-test="conversation-row"]')).toContainText('早上好呀')
  await expect(page.locator('[data-test="conversation-row"]')).toContainText('群聊')

  await page.getByRole('tab', { name: '更新状态' }).click()
  await expect(page.locator('[data-test="logs-update"]')).toBeVisible()
  await expect(page.locator('[data-test="update-version"]')).toContainText('9.9.9')
  await expect(page.locator('[data-test="update-diff"]')).toContainText('落后 2 个提交')
  await expect(page.locator('[data-test="logs-update"]')).toContainText('abc123 修复日志过滤')
  await expect(page.locator('[data-test="update-supervisor"]')).toContainText('失败阶段：install')
  await expect(page.locator('[data-test="update-supervisor"]')).toContainText('依赖安装失败')

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('conversation filters send account and time range, paginate with them, and clear', async ({
  page,
}) => {
  const conversationRequests: URL[] = []
  const filteredConversations = {
    ...conversations,
    account_filter: {
      requested: '10001',
      available: false,
      reason: 'account_not_recorded',
      message: '沟通数据库没有 Bot 账号列，无法按账号筛选；结果未做归属推断。',
    },
    attribution: {
      available: false,
      reason: 'attribution_not_recorded',
      message:
        'muicebot_msg 没有插件归属列，assistant_events 位于独立的 assistant.sqlite3；跨库无法可靠关联，因此这里不推断插件或助手归属。',
    },
  }

  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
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
    if (path === '/api/logs/stream') {
      return route.fulfill({
        status: 200,
        headers: {
          'content-type': 'text/event-stream',
          'cache-control': 'no-store',
        },
        body: 'event: line\ndata: {"line":"2026-12-10 10:00:02 [INFO] stream line"}\n\n',
      })
    }
    if (path === '/api/logs') return route.fulfill({ json: logs })
    if (path === '/api/conversations') {
      conversationRequests.push(url)
      return route.fulfill({ json: filteredConversations })
    }
    if (path === '/api/update') return route.fulfill({ json: update })
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/logs')
  await page.getByRole('tab', { name: '沟通日志' }).click()
  await expect(page.locator('[data-test="conversation-row"]')).toHaveCount(1)
  await expect(page.locator('[data-test="conversation-account-notice"]')).toContainText(
    'account_not_recorded',
  )
  await expect(page.locator('[data-test="conversation-attribution-notice"]')).toContainText(
    '不推断',
  )

  await page.locator('[data-test="conv-account"]').fill('10001')
  await page.locator('[data-test="conv-since"]').fill('2026-12-10T09:00')
  await page.locator('[data-test="conv-until"]').fill('2026-12-10T11:00')
  await page.locator('[data-test="conv-keyword"]').fill('早上好')
  await page.getByRole('button', { name: '查询', exact: true }).click()

  await expect.poll(() => conversationRequests.at(-1)?.searchParams.get('account')).toBe('10001')
  const applied = conversationRequests.at(-1)!
  expect(applied.searchParams.get('since')).toBe('2026-12-10T09:00')
  expect(applied.searchParams.get('until')).toBe('2026-12-10T11:00')
  expect(applied.searchParams.get('keyword')).toBe('早上好')
  await expect(page.getByRole('button', { name: '查询', exact: true })).toBeEnabled()

  await page.getByRole('button', { name: '加载更早' }).click()
  await expect.poll(() => conversationRequests.at(-1)?.searchParams.has('before')).toBe(true)
  const paged = conversationRequests.at(-1)!
  expect(paged.searchParams.get('account')).toBe('10001')
  expect(paged.searchParams.get('since')).toBe('2026-12-10T09:00')

  await page.locator('[data-test="conv-clear"]').click()
  await expect.poll(() => conversationRequests.at(-1)?.searchParams.has('account')).toBe(false)
  await expect(page.locator('[data-test="conv-account"]')).toHaveValue('')
  await expect(page.locator('[data-test="conv-since"]')).toHaveValue('')
  await expect(page.locator('[data-test="conv-until"]')).toHaveValue('')
  await expect(page.locator('[data-test="conv-keyword"]')).toHaveValue('')
  const cleared = conversationRequests.at(-1)!
  expect(cleared.searchParams.has('since')).toBe(false)
  expect(cleared.searchParams.has('until')).toBe(false)
  expect(cleared.searchParams.has('keyword')).toBe(false)
})
