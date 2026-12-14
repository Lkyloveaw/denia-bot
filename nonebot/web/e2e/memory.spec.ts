import { expect, test } from '@playwright/test'

const memories = [
  {
    id: 7,
    text: '用户喜欢喝咖啡',
    source: 'private',
    created_at: '2026-12-01 08:00:00',
    kind: 'fact',
    scope_id: 'private',
    confidence: 0.8,
    observation_count: 2,
  },
  {
    id: 8,
    text: '用户在群里很少发言',
    source: 'group',
    created_at: '2026-12-02 09:00:00',
    kind: 'impression',
    scope_id: '123456',
    confidence: 0.6,
    observation_count: 1,
  },
]

test('memory page saves settings and edits metadata', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  let settingsBody: unknown = null
  let updateBody: unknown = null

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
      return route.fulfill({ json: { users: ['10001'], groups: [], weather: {}, pushes: [], epic: {} } })
    }
    if (path === '/api/memory/settings' && request.method() === 'GET') {
      return route.fulfill({ json: { settings: { enabled: true, group_limit: 5, private_limit: 30 } } })
    }
    if (path === '/api/memory/settings' && request.method() === 'POST') {
      settingsBody = request.postDataJSON()
      const body = settingsBody as { settings: Record<string, unknown> }
      return route.fulfill({ json: { settings: body.settings } })
    }
    if (path === '/api/user/10001') {
      return route.fulfill({
        json: {
          memories,
          enabled: true,
          stats: { memories: 2, relations: 1, conflicts: 0, observations: 3 },
        },
      })
    }
    if (path === '/api/user/10002') {
      return route.fulfill({
        json: {
          memories,
          enabled: true,
          stats: { memories: 2, relations: 1, conflicts: 0, observations: 3 },
        },
      })
    }
    if (path === '/api/memory/update' && request.method() === 'POST') {
      updateBody = request.postDataJSON()
      return route.fulfill({ json: { ok: true, memory: {} } })
    }
    if (path === '/api/memory' && request.method() === 'POST') {
      return route.fulfill({ json: { ok: true } })
    }
    return route.fulfill({ json: {} })
  })
  // Vite dev serves modules under /src/...; keep the mock globs from
  // swallowing them (including /src/router/legacy-hash.ts) without a build.
  await page.route('**/src/**', (route) => route.continue())

  await page.goto('/#/memory')
  await expect(page.locator('h1')).toHaveText('记忆')
  await expect(page.locator('[data-test=memory-page]')).toBeVisible()

  await page.locator('#memory-group-limit').fill('7')
  await page.getByRole('button', { name: '保存设置' }).click()
  await expect(page.getByText('记忆设置已保存')).toBeVisible()
  expect(settingsBody).toEqual({
    settings: { enabled: true, group_limit: 7, private_limit: 30 },
  })

  await page.getByRole('button', { name: '10001' }).click()
  await expect(page.locator('[data-test=memory-list]')).toBeVisible()
  await expect(page.getByText('用户喜欢喝咖啡')).toBeVisible()

  const lookup = page.getByRole('combobox', { name: 'QQ 号' })
  await lookup.fill('10001')
  await expect(page.getByRole('option', { name: '10001' })).toBeVisible()
  await lookup.press('Enter')
  await page.getByRole('button', { name: '加载记忆' }).click()
  await expect(page.locator('[data-test=memory-list]')).toBeVisible()

  await page.getByRole('button', { name: '群聊', exact: true }).click()
  await expect(page.getByText('用户喜欢喝咖啡')).toHaveCount(0)
  await expect(page.getByText('用户在群里很少发言')).toBeVisible()
  await page.getByRole('button', { name: '全部', exact: true }).click()

  await page.getByRole('button', { name: '编辑' }).first().click()
  await expect(page.getByRole('dialog', { name: '编辑记忆' })).toBeVisible()
  await page.locator('#memory-edit-text').fill('用户每天都要喝咖啡')
  await page.getByRole('button', { name: '记忆类型' }).click()
  await page.locator('.listbox-option').filter({ hasText: '印象' }).click()
  await page.locator('#memory-edit-confidence').fill('0.65')
  await page.getByRole('button', { name: '保存', exact: true }).click()

  await expect(page.getByText('记忆已保存')).toBeVisible()
  expect(updateBody).toEqual({
    user: '10001',
    id: 7,
    text: '用户每天都要喝咖啡',
    kind: 'impression',
    scope_id: 'private',
    confidence: 0.65,
  })

  await lookup.fill('10002')
  await page.getByRole('button', { name: '加载记忆' }).click()
  await expect(page.locator('[data-test=memory-list]')).toBeVisible()
  await expect(page.getByText('用户在群里很少发言')).toBeVisible()
  expect(pageErrors).toEqual([])
})

test('memory page resolves candidates and shows origin with relations', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const actions: Record<string, unknown>[] = []
  let candidates = [
    {
      id: 11,
      text: '用户每天都要喝咖啡',
      source: 'private',
      similar_id: 7,
      reason: 'similar',
      confidence: 0.8,
      similar_text: '用户喜欢喝咖啡',
    },
    {
      id: 12,
      text: '用户其实讨厌咖啡',
      source: 'group',
      similar_id: 7,
      reason: 'conflict',
      confidence: 0.7,
      similar_text: '用户喜欢喝咖啡',
    },
    {
      id: 13,
      text: '用户半夜也会喝咖啡',
      source: 'private',
      similar_id: null,
      reason: 'capacity',
      confidence: 0.5,
      similar_text: null,
    },
  ]
  const memories = [
    {
      id: 7,
      text: '用户喜欢喝咖啡',
      source: 'group',
      created_at: '2026-12-01 08:00:00',
      kind: 'fact',
      scope_id: '123456',
      confidence: 0.8,
      observation_count: 2,
      origin: {
        group_id: '123456',
        bot_id: '10000',
        origin_ts: 1760000000,
        participants: [
          { id: '10001', name: '小明' },
          { id: '10002', name: '小红' },
        ],
      },
      relations: [
        {
          id: 8,
          user_id: '10001',
          text: '用户在群里很少发言',
          kind: 'contradicts',
          weight: 0.9,
          origin: 'model',
          scope: 'same',
        },
        {
          id: 9,
          user_id: '10003',
          text: '其他用户也喜欢咖啡',
          kind: 'related',
          weight: 0.4,
          origin: 'vector',
          scope: 'cross',
        },
      ],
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
        json: { users: ['10001'], groups: [], weather: {}, pushes: [], epic: {} },
      })
    }
    if (path === '/api/memory/settings') {
      return route.fulfill({
        json: { settings: { enabled: true, group_limit: 5, private_limit: 30 } },
      })
    }
    if (path === '/api/user/10001') {
      return route.fulfill({
        json: {
          memories,
          candidates,
          enabled: true,
          stats: { memories: 1, relations: 1, cross_relations: 1, conflicts: 1, observations: 2 },
        },
      })
    }
    if (path === '/api/memory' && request.method() === 'POST') {
      const body = request.postDataJSON() as Record<string, unknown>
      actions.push(body)
      const id = Number(body.id)
      candidates = candidates.filter((candidate) => candidate.id !== id)
      return route.fulfill({ json: { ok: true } })
    }
    return route.fulfill({ json: {} })
  })
  await page.route('**/src/**', (route) => route.continue())

  await page.goto('/#/memory')
  await page.getByRole('button', { name: '10001' }).click()
  await expect(page.locator('[data-test=memory-list]')).toBeVisible()

  await expect(page.locator('[data-test=memory-origin]').first()).toContainText('群 123456')
  await expect(page.locator('[data-test=memory-origin]').first()).toContainText('小明(10001)')
  await expect(page.locator('[data-test=memory-origin]').first()).toContainText('共 2 次提及')
  await expect(page.locator('[data-test=memory-relations]').first()).toContainText(
    '矛盾 #8',
  )
  await expect(page.locator('[data-test=memory-relations]').first()).toContainText(
    '用户 10003 #9',
  )
  await expect(page.locator('[data-test=memory-candidates]')).toBeVisible()
  await expect(page.locator('[data-test=memory-candidate]')).toHaveCount(3)

  await page
    .locator('[data-test=memory-candidate]')
    .filter({ hasText: '用户每天都要喝咖啡' })
    .locator('[data-test=memory-candidate-accept]')
    .click()
  await expect(page.getByText('候选已接受')).toBeVisible()
  expect(actions.at(-1)).toEqual({ user: '10001', action: 'accept', id: 11 })
  await expect(page.locator('[data-test=memory-candidate]')).toHaveCount(2)

  await page
    .locator('[data-test=memory-candidate]')
    .filter({ hasText: '用户其实讨厌咖啡' })
    .locator('[data-test=memory-candidate-replace]')
    .click()
  const replaceDialog = page.getByRole('dialog', { name: '替换记忆' })
  await expect(replaceDialog).toBeVisible()
  await replaceDialog.getByRole('button', { name: '替换' }).click()
  await expect(page.getByText('记忆已替换')).toBeVisible()
  expect(actions.at(-1)).toEqual({ user: '10001', action: 'replace', id: 12 })
  await expect(page.locator('[data-test=memory-candidate]')).toHaveCount(1)

  await page
    .locator('[data-test=memory-candidate]')
    .filter({ hasText: '用户半夜也会喝咖啡' })
    .locator('[data-test=memory-candidate-discard]')
    .click()
  const discardDialog = page.getByRole('dialog', { name: '丢弃候选' })
  await expect(discardDialog).toBeVisible()
  await discardDialog.getByRole('button', { name: '丢弃' }).click()
  await expect(page.getByText('候选已丢弃')).toBeVisible()
  expect(actions.at(-1)).toEqual({ user: '10001', action: 'discard', id: 13 })
  await expect(page.locator('[data-test=memory-candidates-empty]')).toBeVisible()
  expect(pageErrors).toEqual([])
})
