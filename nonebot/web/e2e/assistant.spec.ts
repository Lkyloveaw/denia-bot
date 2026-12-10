import { expect, test } from '@playwright/test'

type TaskRow = {
  id: string
  status: string
  tool: string
  prompt: string
  created_at: number
  updated_at: number
  result: string | null
  error: string | null
}

const CREATED_AT = 1765359000
const BUILT_AT = '2026-12-10T00:00:00Z'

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
