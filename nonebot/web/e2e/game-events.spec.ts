import { expect, test, type Page } from '@playwright/test'

type Call = {
  path: string
  method: string
  body: Record<string, unknown>
  search: string
  csrf: string
}

type GameState = {
  status: string
  initial_count: number
  sent_count: number
}

type Subscription = {
  id: string
  revision: number
  bot_id: string
  kind: string
  target_id: string
  enabled: boolean
  games: string[]
  thresholds: number[] | null
  include_keywords: string[]
  exclude_keywords: string[]
  cover_mode: string | null
  access_allowed: boolean
  paused: boolean
  pause_reasons: string[]
  bot_online: boolean
  game_states: Record<string, GameState>
}

type Urgent = {
  bot_id: string
  user_id: string
  revision: number
  enabled: boolean
  games: string[]
  include_keywords: string[]
  exclude_keywords: string[]
  origin_session: string
  access_allowed: boolean
  paused: boolean
  pause_reasons: string[]
  bot_online: boolean
}

type Delivery = {
  id: number
  bot_id: string
  kind: string
  target_id: string
  game_id: string
  status: string
  detail: string
  at: number
}

type Job = {
  id: string
  status: string
  mode: string
  games: string[] | null
  bot_id: string
  created_at: number
  claimed_at: number | null
  finished_at: number | null
  result: unknown
  error: string
}

type State = {
  revision: number
  settings: Record<string, unknown>
  subscriptions: Subscription[]
  urgent: Urgent[]
  deliveries: Delivery[]
  jobs: Job[]
  calls: Call[]
  conflictSettings: boolean
  conflictSubscriptionDelete: boolean
}

const NOW = 1765000000
const games = [
  { id: 'sr', name: '崩坏：星穹铁道', canonical_name: '崩坏：星穹铁道', source: 'sra' },
  { id: 'ys', name: '原神', canonical_name: '原神', source: 'sra' },
]

function defaultSettings(revision: number): Record<string, unknown> {
  return {
    revision,
    enabled: true,
    group_enabled: true,
    private_enabled: true,
    whitelist: [],
    blacklist: [],
    poll_minutes: 30,
    thresholds: [7, 3, 1],
    notify_new: true,
    notify_on_subscribe: true,
    lookahead_days: 45,
    max_new_per_cycle: 8,
    remind_only_active: true,
    cover_mode: 'image',
    include_description: false,
    use_forward: false,
    cover_max_total_mb: 5,
    cover_max_width: 720,
    source_sra: true,
    source_akedata: true,
    source_prts: true,
    include_gacha: true,
    urgent_enabled: false,
    urgent_trigger_days: 1,
    urgent_repeat_minutes: 120,
    urgent_daily_limit: 3,
    quiet_start: 23,
    quiet_end: 8,
    aliases: {},
  }
}

function initialState(): State {
  return {
    revision: 3,
    settings: defaultSettings(3),
    subscriptions: [
      {
        id: 'sub-existing',
        revision: 2,
        bot_id: '10001',
        kind: 'group',
        target_id: '20001',
        enabled: true,
        games: ['sr'],
        thresholds: null,
        include_keywords: [],
        exclude_keywords: [],
        cover_mode: null,
        access_allowed: true,
        paused: false,
        pause_reasons: [],
        bot_online: true,
        game_states: { sr: { status: 'ready', initial_count: 2, sent_count: 2 } },
      },
    ],
    urgent: [],
    deliveries: [
      {
        id: 2,
        bot_id: '10001',
        kind: 'group',
        target_id: '20001',
        game_id: 'sr',
        status: 'success',
        detail: '',
        at: NOW - 120,
      },
      {
        id: 1,
        bot_id: '10001',
        kind: 'group',
        target_id: '20001',
        game_id: 'sr',
        status: 'blocked',
        detail: '会话已被访问策略暂停',
        at: NOW - 3600,
      },
    ],
    jobs: [],
    calls: [],
    conflictSettings: false,
    conflictSubscriptionDelete: false,
  }
}

function overview(state: State): Record<string, unknown> {
  const deliveryCounts: Record<string, number> = {}
  for (const row of state.deliveries) {
    deliveryCounts[row.status] = (deliveryCounts[row.status] ?? 0) + 1
  }
  return {
    now: NOW,
    settings: state.settings,
    runtime: { bots: ['10001'], at: NOW - 20, possibly_offline: false },
    games,
    bot_ids: ['10001'],
    subscriptions: state.subscriptions,
    urgent_targets: state.urgent,
    sources: [
      {
        game_id: 'sr',
        source: 'sra',
        enabled: true,
        cached: true,
        checked_at: NOW - 80,
        fetched_at: NOW - 90,
        version: '2026-12-14',
        stale: false,
        complete: true,
        valid_count: 3,
        expired_count: 1,
        invalid_count: 0,
        backoff_until: null,
        error: '',
        warning: '',
        has_previous: true,
        previous_fetched_at: NOW - 86400,
      },
    ],
    deliveries: state.deliveries,
    delivery_counts: deliveryCounts,
    initializing_count: state.subscriptions.filter((row) =>
      Object.values(row.game_states).some((gameState) => gameState.status === 'initializing'),
    ).length,
    jobs: state.jobs,
  }
}

function previewResponse(search: string): Record<string, unknown> {
  const query = new URLSearchParams(search)
  const diagnostic = query.get('diagnostic') === 'true'
  const gameId = query.get('game_id') || 'sr'
  const event = diagnostic
    ? {
        uid: 'old-event',
        name: '上次非空活动',
        start: NOW - 3 * 86400,
        end: NOW - 2 * 86400,
        description: '诊断用历史缓存',
        tags: ['复刻'],
        extra_times: [{ label: '复刻', at: NOW - 2 * 86400 + 3600 }],
        cover: 'https://example.com/old-cover.png',
        url: 'https://example.com/old',
      }
    : {
        uid: 'event-one',
        name: '星铁版本活动',
        start: NOW - 3600,
        end: NOW + 7 * 86400,
        description: '版本活动介绍',
        tags: ['剧情'],
        extra_times: [],
        cover: 'https://example.com/cover.png',
        url: 'https://example.com/event',
      }
  return {
    game_id: gameId,
    events: [event],
    total: 1,
    omitted: 0,
    cached: true,
    stale: false,
    fetched_at: NOW - 90,
    checked_at: NOW - 80,
    error: '',
    warning: '',
    diagnostic,
    access_allowed: true,
  }
}

async function mockGameEvents(page: Page): Promise<State> {
  const state = initialState()
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()
    let body: Record<string, unknown> = {}
    if (method !== 'GET') {
      try {
        body = (request.postDataJSON() ?? {}) as Record<string, unknown>
      } catch {
        body = {}
      }
    }
    state.calls.push({
      path,
      method,
      body,
      search: url.search,
      csrf: request.headers()['x-csrf-token'] ?? '',
    })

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
    if (path === '/api/game-events' && method === 'GET') {
      return route.fulfill({ json: overview(state) })
    }
    if (path === '/api/game-events/settings' && method === 'POST') {
      if (state.conflictSettings) {
        state.conflictSettings = false
        return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
      }
      if (body.revision !== state.revision) {
        return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
      }
      state.settings = {
        ...state.settings,
        ...(body.settings as Record<string, unknown>),
        revision: state.revision + 1,
      }
      state.revision += 1
      return route.fulfill({ json: { settings: state.settings } })
    }
    if (path === '/api/game-events/subscriptions' && method === 'POST') {
      if (typeof body.id === 'string' && body.id) {
        const row = state.subscriptions.find((item) => item.id === body.id)
        if (!row) return route.fulfill({ status: 409, json: { detail: '订阅已删除' } })
        if (body.revision !== row.revision) {
          return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
        }
        Object.assign(row, body, { revision: row.revision + 1 })
        return route.fulfill({ json: { subscription: row } })
      }
      const gamesValue = Array.isArray(body.games) ? (body.games as string[]) : []
      const created: Subscription = {
        id: `sub-new-${state.subscriptions.length + 1}`,
        revision: 0,
        bot_id: String(body.bot_id ?? ''),
        kind: String(body.kind ?? 'group'),
        target_id: String(body.target_id ?? ''),
        enabled: body.enabled !== false,
        games: gamesValue,
        thresholds: Array.isArray(body.thresholds) ? (body.thresholds as number[]) : null,
        include_keywords: Array.isArray(body.include_keywords)
          ? (body.include_keywords as string[])
          : [],
        exclude_keywords: Array.isArray(body.exclude_keywords)
          ? (body.exclude_keywords as string[])
          : [],
        cover_mode: typeof body.cover_mode === 'string' ? body.cover_mode : null,
        access_allowed: true,
        paused: false,
        pause_reasons: [],
        bot_online: true,
        game_states: Object.fromEntries(
          gamesValue.map(
            (gameId) =>
              [
                gameId,
                { status: 'initializing', initial_count: 0, sent_count: 0 },
              ] as const,
          ),
        ),
      }
      state.subscriptions.push(created)
      return route.fulfill({ json: { subscription: created } })
    }
    if (/^\/api\/game-events\/subscriptions\/[^/]+\/delete$/.test(path) && method === 'POST') {
      const id = decodeURIComponent(path.split('/')[4])
      const index = state.subscriptions.findIndex((item) => item.id === id)
      if (index < 0) return route.fulfill({ status: 404, json: { detail: '订阅不存在' } })
      if (state.conflictSubscriptionDelete) {
        state.conflictSubscriptionDelete = false
        return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
      }
      if (body.revision !== state.subscriptions[index].revision) {
        return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
      }
      state.subscriptions.splice(index, 1)
      return route.fulfill({ json: { ok: true } })
    }
    if (path === '/api/game-events/urgent' && method === 'POST') {
      const botId = String(body.bot_id ?? '')
      const userId = String(body.user_id ?? '')
      const existing = state.urgent.find(
        (item) => item.bot_id === botId && item.user_id === userId,
      )
      if (existing) {
        if (body.revision !== existing.revision) {
          return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
        }
        Object.assign(existing, body, { revision: existing.revision + 1 })
        return route.fulfill({ json: { target: existing } })
      }
      const created: Urgent = {
        bot_id: botId,
        user_id: userId,
        revision: 0,
        enabled: body.enabled !== false,
        games: Array.isArray(body.games) ? (body.games as string[]) : [],
        include_keywords: Array.isArray(body.include_keywords)
          ? (body.include_keywords as string[])
          : [],
        exclude_keywords: Array.isArray(body.exclude_keywords)
          ? (body.exclude_keywords as string[])
          : [],
        origin_session: String(body.origin_session ?? ''),
        access_allowed: true,
        paused: false,
        pause_reasons: [],
        bot_online: true,
      }
      state.urgent.push(created)
      return route.fulfill({ json: { target: created } })
    }
    if (
      /^\/api\/game-events\/urgent\/[^/]+\/[^/]+\/delete$/.test(path) &&
      method === 'POST'
    ) {
      const [, , , , botId, userId] = path.split('/')
      const index = state.urgent.findIndex(
        (item) => item.bot_id === decodeURIComponent(botId) && item.user_id === decodeURIComponent(userId),
      )
      if (index < 0) return route.fulfill({ status: 404, json: { detail: '紧急目标不存在' } })
      if (body.revision !== state.urgent[index].revision) {
        return route.fulfill({ status: 409, json: { detail: '配置已变化，请重新读取后保存' } })
      }
      state.urgent.splice(index, 1)
      return route.fulfill({ json: { ok: true } })
    }
    if (path === '/api/game-events/refresh' && method === 'POST') {
      const mode = String(body.mode ?? 'data')
      if (mode === 'check' && !body.bot_id) {
        return route.fulfill({ status: 400, json: { detail: '检查推送须明确指定机器人账号' } })
      }
      const job: Job = {
        id: `job-${state.jobs.length + 1}`,
        status: 'pending',
        mode,
        games: Array.isArray(body.games) ? (body.games as string[]) : null,
        bot_id: String(body.bot_id ?? ''),
        created_at: NOW,
        claimed_at: null,
        finished_at: null,
        result: null,
        error: '',
      }
      state.jobs.unshift(job)
      return route.fulfill({ status: 202, json: { job } })
    }
    if (path === '/api/game-events/preview' && method === 'GET') {
      return route.fulfill({ json: previewResponse(url.search) })
    }
    return route.fulfill({ json: {} })
  })
  return state
}

test('subscriptions overview links to the game events manager', async ({ page }) => {
  await mockGameEvents(page)
  await page.goto('/#/subscriptions')
  const link = page.locator('[data-test=subscriptions-game-link]')
  await expect(link).toHaveAttribute('href', '#/subscriptions/game')
  await link.click()
  await expect(page).toHaveURL(/#\/subscriptions\/game$/)
  await expect(page.locator('h1')).toHaveText('游戏活动')
  await expect(page.locator('[data-test=game-events-page]')).toBeVisible()
})

test('game events page loads and saves settings with revision conflict recovery', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockGameEvents(page)

  await page.goto('/#/subscriptions/game')
  await expect(page.locator('h1')).toHaveText('游戏活动')
  await expect(page.locator('[data-test=game-events-page]')).toBeVisible()
  await expect(page.locator('[data-test=game-events-summary]')).toContainText('1 个订阅')
  await expect(page.locator('[data-test=game-events-summary]')).toContainText('记录账号：10001')
  await expect(page.locator('[data-test=game-settings-version]')).toContainText('版本 3')
  await expect(page.locator('[data-test=game-subscription-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=game-source-row]')).toContainText('正常')
  await expect(page.locator('select')).toHaveCount(0)
  expect(pageErrors).toEqual([])

  await page.locator('[data-test=game-setting-thresholds]').fill('0')
  await page.locator('[data-test=game-settings-save]').click()
  await expect(page.locator('[data-test=game-settings-error]')).toContainText('请先修正')
  expect(state.calls.some((call) => call.path === '/api/game-events/settings')).toBe(false)

  await page.locator('[data-test=game-setting-thresholds]').fill('5, 2')
  await page.locator('[data-test=game-setting-poll-minutes]').fill('45')
  const groupSwitch = page.getByRole('switch', { name: '允许群聊使用' })
  await groupSwitch.click()
  await expect(groupSwitch).not.toBeChecked()

  const saveResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/settings' &&
      response.request().method() === 'POST',
  )
  await page.locator('[data-test=game-settings-save]').click()
  const response = await saveResponse
  const saveBody = response.request().postDataJSON() as {
    revision: number
    settings: Record<string, unknown>
  }
  expect(saveBody.revision).toBe(3)
  expect(saveBody.settings).toMatchObject({
    poll_minutes: 45,
    thresholds: [5, 2],
    group_enabled: false,
    whitelist: [],
    aliases: {},
  })
  expect(response.request().headers()['x-csrf-token']).toBe('csrf-token')
  await expect(page.getByText('游戏活动全局设置已保存')).toBeVisible()
  await expect(page.locator('[data-test=game-settings-version]')).toContainText('版本 4')

  state.conflictSettings = true
  await page.locator('[data-test=game-setting-poll-minutes]').fill('46')
  await page.locator('[data-test=game-settings-save]').click()
  await expect(page.locator('[data-test=game-events-conflict]')).toContainText('配置已变化')
  await page.locator('[data-test=game-events-conflict-reload]').click()
  await expect(page.locator('[data-test=game-events-conflict]')).toHaveCount(0)
  await expect(page.locator('[data-test=game-setting-poll-minutes]')).toHaveValue('45')
  expect(pageErrors).toEqual([])
})

test('game events subscription editor creates, pauses and deletes with 409 recovery', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockGameEvents(page)

  await page.goto('/#/subscriptions/game')
  await expect(page.locator('[data-test=game-subscription-row]')).toHaveCount(1)

  await page.getByRole('button', { name: '新增订阅' }).click()
  const editor = page.locator('[data-test=game-subscription-editor]')
  await expect(editor).toBeVisible()
  await editor.locator('[data-test=game-sub-bot]').fill('10002')
  await editor.locator('[data-test=game-sub-target]').fill('30002')
  await editor.locator('[data-test=game-sub-game-sr]').check()
  await editor.locator('[data-test=game-sub-game-ys]').check()
  await editor.getByRole('button', { name: '订阅提醒档位' }).click()
  await page.getByRole('option', { name: '自定义天数' }).click()
  await editor.locator('[data-test=game-sub-thresholds]').fill('7, 1')
  await editor.locator('[data-test=game-sub-include]').fill('版本\n剧情')

  const createResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/subscriptions' &&
      response.request().method() === 'POST',
  )
  await editor.locator('[data-test=game-sub-save]').click()
  const created = await createResponse
  expect(created.request().postDataJSON()).toMatchObject({
    bot_id: '10002',
    kind: 'group',
    target_id: '30002',
    enabled: true,
    games: ['sr', 'ys'],
    thresholds: [7, 1],
    include_keywords: ['版本', '剧情'],
    exclude_keywords: [],
    cover_mode: null,
  })
  await expect(page.getByText('游戏活动订阅已保存')).toBeVisible()
  await expect(page.locator('[data-test=game-subscription-row]')).toHaveCount(2)
  await expect(editor).toContainText('编辑订阅')
  await expect(editor.locator('[data-test=game-sub-bot]')).toBeDisabled()

  const existingRow = page
    .locator('[data-test=game-subscription-row]')
    .filter({ hasText: '20001' })
  const pauseResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/subscriptions' &&
      response.request().method() === 'POST',
  )
  await existingRow.getByRole('button', { name: '暂停' }).click()
  const paused = await pauseResponse
  expect(paused.request().postDataJSON()).toEqual({
    id: 'sub-existing',
    revision: 2,
    enabled: false,
  })
  await expect(existingRow).toContainText('停用')

  state.conflictSubscriptionDelete = true
  const newRow = page
    .locator('[data-test=game-subscription-row]')
    .filter({ hasText: '30002' })
  await newRow.getByRole('button', { name: '删除' }).click()
  const conflictDialog = page.getByRole('dialog', { name: '删除订阅？' })
  await expect(conflictDialog).toBeVisible()
  await conflictDialog.getByRole('button', { name: '删除' }).click()
  await expect(page.locator('[data-test=game-events-conflict]')).toContainText('配置已变化')
  await expect(page.locator('[data-test=game-subscription-row]')).toHaveCount(2)

  await page.locator('[data-test=game-events-conflict-reload]').click()
  await expect(page.locator('[data-test=game-events-conflict]')).toHaveCount(0)
  await expect(page.locator('[data-test=game-subscription-editor]')).toHaveCount(0)

  await newRow.getByRole('button', { name: '删除' }).click()
  const deleteDialog = page.getByRole('dialog', { name: '删除订阅？' })
  await expect(deleteDialog).toBeVisible()
  const deleteResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/subscriptions/sub-new-2/delete',
  )
  await deleteDialog.getByRole('button', { name: '删除' }).click()
  const deleted = await deleteResponse
  expect(deleted.request().postDataJSON()).toEqual({ revision: 0 })
  await expect(page.getByText('订阅已删除')).toBeVisible()
  await expect(page.locator('[data-test=game-subscription-row]')).toHaveCount(1)
  expect(pageErrors).toEqual([])
})

test('game events urgent target, refresh, preview and delivery log stay reachable', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockGameEvents(page)

  await page.goto('/#/subscriptions/game')
  await expect(page.locator('[data-test=game-delivery-row]')).toHaveCount(2)
  await expect(page.locator('[data-test=game-deliveries]')).toContainText('策略拦截')
  await expect(page.locator('[data-test=game-deliveries]')).toContainText('会话已被访问策略暂停')

  await page.getByRole('button', { name: '新增紧急目标' }).click()
  const editor = page.locator('[data-test=game-urgent-editor]')
  await editor.locator('[data-test=game-urgent-bot]').fill('10001')
  await editor.locator('[data-test=game-urgent-user]').fill('30001')
  await editor.locator('[data-test=game-urgent-origin]').fill('group:20001')
  await editor.locator('[data-test=game-urgent-game-sr]').check()
  await editor.locator('[data-test=game-urgent-include]').fill('限定')

  const urgentResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/urgent' &&
      response.request().method() === 'POST',
  )
  await editor.locator('[data-test=game-urgent-save]').click()
  const urgent = await urgentResponse
  expect(urgent.request().postDataJSON()).toMatchObject({
    bot_id: '10001',
    user_id: '30001',
    origin_session: 'group:20001',
    enabled: true,
    games: ['sr'],
    include_keywords: ['限定'],
  })
  await expect(page.getByText('紧急私聊目标已保存')).toBeVisible()
  await expect(page.locator('[data-test=game-urgent-row]')).toHaveCount(1)
  await expect(editor).toContainText('编辑紧急目标')

  const urgentRow = page.locator('[data-test=game-urgent-row]')
  const urgentPauseResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/urgent' &&
      response.request().method() === 'POST',
  )
  await urgentRow.getByRole('button', { name: '暂停' }).click()
  const urgentPaused = await urgentPauseResponse
  expect(urgentPaused.request().postDataJSON()).toEqual({
    bot_id: '10001',
    user_id: '30001',
    revision: 0,
    enabled: false,
  })
  await expect(urgentRow).toContainText('停用')

  await urgentRow.getByRole('button', { name: '删除' }).click()
  const urgentDialog = page.getByRole('dialog', { name: '删除紧急目标？' })
  await expect(urgentDialog).toBeVisible()
  const urgentDeleteResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/urgent/10001/30001/delete',
  )
  await urgentDialog.getByRole('button', { name: '删除' }).click()
  const urgentDeleted = await urgentDeleteResponse
  expect(urgentDeleted.request().postDataJSON()).toEqual({ revision: 1 })
  await expect(page.getByText('紧急目标已删除')).toBeVisible()
  await expect(page.locator('[data-test=game-urgent-row]')).toHaveCount(0)

  await page.locator('[data-test=game-check-push]').click()
  await expect(page.locator('[data-test=game-refresh-error]')).toContainText('明确填写')
  expect(state.calls.some((call) => call.path === '/api/game-events/refresh')).toBe(false)

  await page.locator('[data-test=game-refresh-bot]').fill('10001')
  await page.getByRole('button', { name: '刷新游戏范围' }).click()
  await page.getByRole('option', { name: '原神' }).click()
  const refreshResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/refresh' &&
      response.request().method() === 'POST',
  )
  await page.locator('[data-test=game-check-push]').click()
  const refresh = await refreshResponse
  expect(refresh.request().postDataJSON()).toEqual({
    mode: 'check',
    bot_id: '10001',
    games: ['ys'],
  })
  await expect(page.locator('[data-test=game-refresh-notice]')).toContainText('job-1')
  await expect(page.locator('[data-test=game-job-row]')).toContainText('检查并推送')

  const previewResponsePromise = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/game-events/preview',
  )
  await page
    .locator('[data-test=game-subscription-row]')
    .filter({ hasText: '20001' })
    .getByRole('button', { name: '缓存预览' })
    .click()
  const previewCall = await previewResponsePromise
  const previewUrl = new URL(previewCall.url())
  expect(previewUrl.searchParams.get('game_id')).toBe('sr')
  expect(previewUrl.searchParams.get('subscription_id')).toBe('sub-existing')
  await expect(page.locator('[data-test=game-preview-state]')).toContainText('缓存')
  await expect(page.locator('[data-test=game-preview-event]')).toContainText('星铁版本活动')
  await expect(page.locator('[data-test=game-preview-event]')).toContainText('版本活动介绍')
  await expect(page.locator('[data-test=game-preview-event] a')).toHaveCount(2)

  const diagnosticPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/game-events/preview' &&
      new URL(response.url()).searchParams.get('diagnostic') === 'true',
  )
  await page.getByRole('button', { name: '上次非空快照（诊断）' }).click()
  await diagnosticPromise
  await expect(page.locator('[data-test=game-preview-state]')).toContainText('上次非空快照')
  await expect(page.locator('[data-test=game-preview-event]')).toContainText('上次非空活动')
  expect(pageErrors).toEqual([])
})

test('game events editors fit a 390px viewport without horizontal overflow', async ({
  page,
}, testInfo) => {
  test.skip(!testInfo.project.name.startsWith('mobile'), 'mobile layout check')
  await mockGameEvents(page)
  await page.goto('/#/subscriptions/game')
  await expect(page.locator('[data-test=game-events-page]')).toBeVisible()
  await page.getByRole('button', { name: '新增订阅' }).click()
  await page.getByRole('button', { name: '新增紧急目标' }).click()
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
})
