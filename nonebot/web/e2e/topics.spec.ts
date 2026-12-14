import { expect, test } from '@playwright/test'

const stateGroups = [
  { group_id: '10001', enabled: true },
  { group_id: '10002', enabled: false },
]

test('topics page loads groups, handles empty/disabled states and confirms actions', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const actions: unknown[] = []
  const enabledByGroup = new Map<string, boolean>([
    ['00999', true],
    ['10001', true],
    ['10002', false],
  ])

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
          build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
          features: {},
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/state') {
      return route.fulfill({
        json: { groups: stateGroups, users: [], weather: {}, pushes: [], epic: {} },
      })
    }
    if (path.startsWith('/api/group/')) {
      const groupId = decodeURIComponent(path.slice('/api/group/'.length))
      if (groupId === '10001') {
        return route.fulfill({
          json: {
            enabled: true,
            topics: [
              ['咖啡', 5],
              ['旅行', 2],
              ['音乐', 1],
            ],
            speakers: [
              { user_id: '20001', display_name: '小明', count: 6 },
              { user_id: '20002', display_name: '', count: 2 },
            ],
          },
        })
      }
      const enabled = enabledByGroup.get(groupId) ?? false
      return route.fulfill({
        json: { enabled, topics: [], speakers: [] },
      })
    }
    if (path === '/api/topic' && request.method() === 'POST') {
      const body = request.postDataJSON() as { group: string; action: string }
      actions.push(body)
      if (body.action === '清除') enabledByGroup.set(body.group, false)
      else enabledByGroup.set(body.group, body.action === '开')
      return route.fulfill({ json: { ok: true, group: body.group } })
    }
    return route.fulfill({ json: {} })
  })
  // Vite dev serves modules under /src/...; keep the mock globs from
  // swallowing them (including /src/router/legacy-hash.ts) without a build.
  await page.route('**/src/**', (route) => route.continue())

  await page.goto('/#/topics')
  await expect(page.locator('h1')).toHaveText('群话题')
  await expect(page.locator('[data-test=topics-page]')).toBeVisible()
  await expect(page.getByText('选择群聊后查看话题')).toBeVisible()
  await expect(page.locator('[data-test=topics-status]')).toContainText('暂无群统计')

  const picker = page.locator('.listbox-button')
  await picker.click()
  await page.getByRole('option', { name: '10001（开启）' }).click()
  await expect(page.locator('[data-test=topics-status]')).toContainText('统计已开启，最近约 7 天')
  await expect(page.locator('[data-test=topic-cloud]')).toContainText('咖啡')
  await expect(page.locator('[data-test=topic-ranking]')).toContainText('咖啡')
  await expect(page.locator('[data-test=topic-ranking]')).toContainText('5 条')
  await expect(page.locator('[data-test=speaker-ranking]')).toContainText('小明 (20001)')
  await expect(page.locator('[data-test=speaker-ranking]')).toContainText('2 条')

  await picker.click()
  await page.getByRole('option', { name: '10002（关闭）' }).click()
  await expect(page.getByText('该群的话题统计已关闭')).toBeVisible()
  await expect(page.locator('[data-test=topics-status]')).toContainText('统计已关闭')

  const manual = page.locator('[data-test=topics-manual]')
  const load = page.locator('[data-test=topics-load]')
  await manual.fill('abc')
  await load.click()
  await expect(page.locator('[data-test=topics-error]')).toHaveText('群号无效')
  await manual.fill('000')
  await load.click()
  await expect(page.locator('[data-test=topics-error]')).toHaveText('群号无效')
  expect(actions).toEqual([])

  await manual.fill('00999')
  await load.click()
  await expect(
    page.getByText('暂时还没有话题，等待群里产生更多聊天后再来看看'),
  ).toBeVisible()
  await expect(page.getByText('暂无发言统计。')).toBeVisible()

  await page.locator('[data-test=topics-clear]').click()
  const dialog = page.getByRole('dialog', { name: '清除话题统计' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '取消' }).click()
  await expect(dialog).toHaveCount(0)
  expect(actions).toEqual([])

  await page.locator('[data-test=topics-clear]').click()
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '清除' }).click()
  await expect(page.locator('[data-test=topics-status]')).toContainText('统计已关闭')
  expect(actions).toEqual([{ group: '00999', action: '清除' }])

  await page.locator('[data-test=topics-open]').click()
  await expect(page.locator('[data-test=topics-status]')).toContainText('统计已开启，最近约 7 天')
  expect(actions).toEqual([
    { group: '00999', action: '清除' },
    { group: '00999', action: '开' },
  ])

  await picker.click()
  await expect(page.getByRole('option', { name: '00999（开启）' })).toBeVisible()
  await page.keyboard.press('Escape')

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})
