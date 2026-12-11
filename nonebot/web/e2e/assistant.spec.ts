import { expect, test } from '@playwright/test'

type Attachment = {
  name: string
  kind: string
  url: string
}

type TaskRow = {
  id: string
  status: string
  tool: string
  prompt: string
  created_at: number
  updated_at: number
  result: string | null
  error: string | null
  attachments: Attachment[]
}

type WarmupConfig = {
  enabled: boolean
  groups: string[]
  private: boolean
  quiet_start: string
  quiet_end: string
  daily_cap: number
  probability: number
}

const CREATED_AT = 1765359000
const BUILT_AT = '2026-12-10T00:00:00Z'
const WARMUP_DEFAULTS: WarmupConfig = {
  enabled: false,
  groups: [],
  private: false,
  quiet_start: '23:00',
  quiet_end: '08:00',
  daily_cap: 30,
  probability: 0,
}

function makeTask(overrides: Partial<TaskRow> = {}): TaskRow {
  return {
    id: 'task-1',
    status: 'queued',
    tool: 'status',
    prompt: '',
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    result: null,
    error: null,
    attachments: [],
    ...overrides,
  }
}

function countTasks(tasks: TaskRow[]): Record<string, number> {
  const counts: Record<string, number> = {
    queued: 0,
    running: 0,
    done: 0,
    failed: 0,
    cancelled: 0,
  }
  for (const task of tasks) counts[task.status] = (counts[task.status] ?? 0) + 1
  return counts
}

test('assistant submits a task and shows its event timeline without errors', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  let tasks: TaskRow[] = [
    makeTask({
      id: 'task-41',
      status: 'done',
      prompt: '检查每日状态',
      result: 'Bot 在线',
      updated_at: CREATED_AT - 120,
    }),
  ]
  let submitted: unknown = null
  let nextId = 42

  const events = [
    {
      id: 1,
      stage: 'queued',
      tool: 'status',
      ok: true,
      error: null,
      detail: '任务已进入队列',
      duration: 0.02,
      at: CREATED_AT,
    },
    {
      id: 2,
      stage: 'running',
      tool: 'status',
      ok: true,
      error: null,
      detail: '读取 Bot 与 QQ 连接状态',
      duration: 1.25,
      at: CREATED_AT + 1,
    },
    {
      id: 3,
      stage: 'running',
      tool: 'status',
      ok: false,
      error: 'QQ 连接超时',
      detail: '状态查询未完成',
      duration: 2.5,
      at: CREATED_AT + 3,
    },
  ]

  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') {
      return route.fulfill({
        json: {
          version: 'test',
          package_version: 'test',
          build: { commit: 'test', built_at: BUILT_AT },
          features: { assistant: true },
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/assistant/tasks') {
      if (request.method() === 'POST') {
        submitted = request.postDataJSON()
        const body = submitted as { prompt?: string }
        const created = makeTask({ id: `task-${nextId}`, prompt: body.prompt ?? '' })
        nextId += 1
        tasks = [created, ...tasks]
        return route.fulfill({ status: 202, json: { task: created } })
      }
      return route.fulfill({ json: { tasks, counts: countTasks(tasks) } })
    }
    if (path === '/api/assistant/warmup') {
      if (request.method() === 'POST') {
        return route.fulfill({ json: request.postDataJSON() })
      }
      return route.fulfill({ json: WARMUP_DEFAULTS })
    }
    const detail = path.match(/^\/api\/assistant\/tasks\/([^/]+)$/)
    if (detail) {
      const id = decodeURIComponent(detail[1])
      const task = tasks.find((item) => item.id === id)
      if (!task) {
        return route.fulfill({ status: 404, json: { detail: '任务不存在' } })
      }
      return route.fulfill({
        json: {
          task: { ...task, status: 'running', updated_at: CREATED_AT + 3 },
          events,
        },
      })
    }
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/assistant')

  await expect(page.locator('h1')).toHaveCount(1)
  await expect(page.locator('[data-test="assistant-composer"]')).toBeVisible()
  await expect(page.locator('[data-test="assistant-task-row"]')).toHaveCount(1)
  await expect(page.locator('[data-test="assistant-task-row"]')).toContainText('已完成')

  await page.locator('[data-test="assistant-prompt"]').fill('检查 QQ 连接状态')
  await page.locator('[data-test="assistant-submit"]').click()

  await expect.poll(() => submitted).toEqual({
    tool: 'status',
    args: {},
    prompt: '检查 QQ 连接状态',
  })

  const newRow = page.locator('[data-test="assistant-task-row"]').first()
  await expect(newRow).toContainText('排队中')
  await expect(newRow).toContainText('运行状态')
  await expect(newRow).toContainText('检查 QQ 连接状态')

  await newRow.click()

  const drawer = page.locator('[role="dialog"]')
  await expect(drawer).toBeVisible()
  await expect(drawer.locator('[data-test="assistant-detail-status"]')).toContainText('执行中')
  await expect(drawer.locator('[data-test="assistant-event"]')).toHaveCount(3)
  await expect(drawer.locator('[data-test="assistant-attachments"]')).toHaveCount(0)

  const drawerEvents = drawer.locator('[data-test="assistant-event"]')
  await expect(drawerEvents.nth(0)).toContainText('排队')
  await expect(drawerEvents.nth(1)).toContainText('读取 Bot 与 QQ 连接状态')
  await expect(drawerEvents.nth(1)).toContainText('1.25 秒')
  await expect(drawerEvents.nth(2)).toContainText('QQ 连接超时')
  await expect(drawerEvents.nth(2)).toContainText('失败')
  await expect(page.locator('[data-test="assistant-list-error"]')).toHaveCount(0)
  await expect(page.locator('[data-test="assistant-detail-error"]')).toHaveCount(0)

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('assistant shows only safe attachment links and hides raw paths', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  const task = makeTask({
    id: 'task-77',
    status: 'done',
    prompt: '导出报告',
    updated_at: CREATED_AT - 30,
    attachments: [
      { name: '状态报告', kind: '链接', url: 'https://example.com/report' },
      { name: '导出文件', kind: '文件', url: '/api/files/export' },
      { name: '系统路径', kind: '文件', url: 'C:\\secret.txt' },
      { name: '脚本', kind: '链接', url: 'javascript:alert(1)' },
    ],
  })

  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') {
      return route.fulfill({
        json: {
          version: 'test',
          package_version: 'test',
          build: { commit: 'test', built_at: BUILT_AT },
          features: { assistant: true },
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/assistant/tasks') {
      return route.fulfill({ json: { tasks: [task], counts: countTasks([task]) } })
    }
    if (path === '/api/assistant/warmup') {
      return route.fulfill({ json: WARMUP_DEFAULTS })
    }
    if (path === '/api/assistant/tasks/task-77') {
      return route.fulfill({ json: { task, events: [] } })
    }
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/assistant')
  await page.locator('[data-test="assistant-task-row"]').click()

  const drawer = page.locator('[role="dialog"]')
  await expect(drawer.locator('[data-test="assistant-attachments"]')).toBeVisible()
  const items = drawer.locator('[data-test="assistant-attachment"]')
  await expect(items).toHaveCount(2)
  const links = items.locator('a')
  await expect(links.nth(0)).toHaveAttribute('href', 'https://example.com/report')
  await expect(links.nth(1)).toHaveAttribute('href', '/api/files/export')
  await expect(drawer).not.toContainText('secret.txt')
  await expect(drawer).not.toContainText('javascript:')

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('assistant loads and saves warmup configuration without errors', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  let saved: unknown = null

  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') {
      return route.fulfill({
        json: {
          version: 'test',
          package_version: 'test',
          build: { commit: 'test', built_at: BUILT_AT },
          features: { assistant: true },
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/assistant/tasks') {
      return route.fulfill({ json: { tasks: [], counts: countTasks([]) } })
    }
    if (path === '/api/assistant/warmup') {
      if (request.method() === 'POST') {
        saved = request.postDataJSON()
        return route.fulfill({ json: saved })
      }
      return route.fulfill({ json: WARMUP_DEFAULTS })
    }
    return route.fulfill({ json: {} })
  })

  await page.goto('/#/assistant')

  const card = page.locator('[data-test="assistant-warmup"]')
  await expect(card).toBeVisible()
  await expect(card).toContainText('暖场配置')
  await expect(page.locator('[data-test="assistant-warmup-quiet-start"]')).toHaveValue(
    WARMUP_DEFAULTS.quiet_start,
  )
  await expect(page.locator('[data-test="assistant-warmup-save"]')).toBeEnabled()
  await expect(
    page.locator('[data-test="assistant-warmup-enabled"] input'),
  ).not.toBeChecked()
  await expect(
    page.locator('[data-test="assistant-warmup-private"] input'),
  ).not.toBeChecked()
  await page.locator('[data-test="assistant-warmup-enabled"] input').check()
  await page.locator('[data-test="assistant-warmup-private"] input').check()

  await page
    .locator('[data-test="assistant-warmup-groups"]')
    .fill('10001, 10002 10002\n10003，10004')
  await page.locator('[data-test="assistant-warmup-quiet-start"]').fill('22:30')
  await page.locator('[data-test="assistant-warmup-quiet-end"]').fill('07:15')
  await page.locator('[data-test="assistant-warmup-cap"]').fill('50')
  await page.locator('[data-test="assistant-warmup-probability"]').fill('0.25')

  await page.locator('[data-test="assistant-warmup-save"]').click()

  await expect.poll(() => saved).toEqual({
    enabled: true,
    groups: ['10001', '10002', '10003', '10004'],
    private: true,
    quiet_start: '22:30',
    quiet_end: '07:15',
    daily_cap: 50,
    probability: 0.25,
  })

  await expect(page.locator('.toast-host')).toContainText('暖场配置已保存')
  await expect(page.locator('[data-test="assistant-warmup-error"]')).toHaveCount(0)
  await expect(page.locator('[data-test="assistant-task-row"]')).toHaveCount(0)

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})
