import { expect, test, type Page, type Route } from '@playwright/test'

type Write = {
  path: string
  body: Record<string, unknown>
  csrf: string | undefined
}

type MockOptions = {
  biliReadonly?: boolean
  weatherError?: boolean
}

function initialState(options: MockOptions) {
  return {
    weather: { host: 'devapi.qweatherapi.com', configured: true },
    pushes: [
      { id: 1, kind: 'group', target: '12345', city: '上海', clock: '08:00', last_date: '2026-12-13' },
    ],
    epic: {
      country: 'CN',
      locale: 'zh-CN',
      targets: [{ kind: 'group', id: '12345' }],
      push_enabled: true,
      poll_minutes: 30,
      include_upcoming: true,
      card_enabled: true,
    },
    bili: {
      available: true,
      source_stopped: false,
      checked_at: 1765000000,
      totals: {
        sessions: 1,
        subscriptions: 1,
        uids: 1,
        deliveries: { pending: 1, sent: 2 },
      },
      sessions: [
        {
          bot: '10001',
          kind: 'group',
          target: '20001',
          target_allowed: true,
          deliveries: { pending: 1, sent: 2 },
          subscriptions: [
            {
              uid: '476092297',
              name: '甲',
              subscribed_at: 1760000000,
              last_check: 1765000000,
              error_code: '',
              error: '',
              gap: false,
              deliveries: { pending: 1, sent: 2 },
            },
          ],
        },
      ],
      config: { enabled: true, interval: 120 },
      targets: ['10001:group:20001'],
      targets_editable: options.biliReadonly !== true,
    },
    disaster: {
      enabled: true,
      sources: {
        jian: { enabled: true, token_configured: true, token_expires_at: '2027-05-01' },
        eqsc: { enabled: true, token_configured: false, token_expires_at: '', poll_seconds: 120 },
        earthquake_free: { enabled: true },
      },
      render: {
        enabled: true,
        remote_url: '',
        timeout_seconds: 20,
        container_name: 'qqbot-disaster-playwright',
      },
      local: { enabled: false, province: '', city: '', latitude: 0, longitude: 0 },
      push: { enabled: true, group_id: '', owner_id: '' },
      filters: {
        weather_min_color: '黄色',
        typhoon_max_distance_km: 1200,
        tsunami_min_level: '信息',
        earthquake_min_magnitude: 4.5,
        earthquake_max_distance_km: 1000,
      },
      options: {
        weather_colors: ['白色', '蓝色', '黄色', '橙色', '红色'],
        tsunami_levels: ['信息', '蓝色', '黄色', '橙色', '红色'],
      },
    },
  }
}

async function installMocks(
  page: Page,
  options: MockOptions = {},
): Promise<{ writes: Write[]; jianTokenConfigured: () => boolean }> {
  const writes: Write[] = []
  const state = initialState(options)

  const fulfillJson = (route: Route, json: object, status = 200) =>
    route.fulfill({ status, json })

  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const method = request.method()

    if (path === '/api/session') {
      return fulfillJson(route, { csrf: 'csrf-token', must_change: false })
    }
    if (path === '/api/meta') {
      return fulfillJson(route, {
        version: 'test',
        package_version: 'test',
        build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
        features: { assistant: false, files: true, image_gen: false, tts: false },
      })
    }
    if (path === '/api/bot-name') {
      return fulfillJson(route, { name: '达妮娅', source: 'default' })
    }
    if (path === '/api/subscriptions') {
      return fulfillJson(route, {
        items: [],
        errors: [],
        generated_at: '2026-12-13T00:00:00+08:00',
      })
    }
    if (path === '/api/subscriptions/summary') {
      return fulfillJson(route, {
        generated_at: '2026-12-13T00:00:00+08:00',
        model: null,
        bullets: [],
        paragraph: '',
        fallback: false,
        error: null,
        sources: [],
        new_ids: [],
        baseline: false,
        cached: false,
        warning: null,
        items_truncated: false,
      })
    }

    if (method === 'GET') {
      if (path === '/api/state') {
        return fulfillJson(route, {
          weather: state.weather,
          pushes: state.pushes,
          epic: state.epic,
        })
      }
      if (path === '/api/bilibili') return fulfillJson(route, state.bili)
      if (path === '/api/disaster') return fulfillJson(route, state.disaster)
      if (path === '/api/disaster/history') {
        return fulfillJson(route, {
          stats: {
            windows: { '24h': { events: 2, pushed: 1 }, '7d': { events: 5, pushed: 3 } },
          },
          events: [
            {
              event_key: 'weather-1',
              kind: 'weather',
              title: '暴雨红色预警',
              status: 'pushed',
              place: '浙江省杭州市',
              last_seen: 1765000000,
              pushes: 2,
              push_ok: 2,
              push_fail: 0,
            },
          ],
        })
      }
      if (path === '/api/disaster/render-status') {
        return fulfillJson(route, { configured: true, ok: false, message: '容器无响应' })
      }
    }

    if (method === 'POST') {
      const parsed: unknown = request.postDataJSON()
      // Every POST from this page sends a JSON object; Playwright types parsed JSON as any.
      const body: Record<string, unknown> =
        typeof parsed === 'object' && parsed !== null
          ? (parsed as Record<string, unknown>)
          : {}
      writes.push({ path, body, csrf: request.headers()['x-csrf-token'] })

      if (path === '/api/weather') {
        if (options.weatherError) {
          return fulfillJson(route, { detail: 'API Host 格式不正确' }, 400)
        }
        if (typeof body.host === 'string') state.weather.host = body.host
        if (typeof body.key === 'string' && body.key) state.weather.configured = true
        return fulfillJson(route, { ok: true })
      }
      if (path === '/api/push') {
        if (body.action === 'delete') {
          const id = Number(body.id)
          state.pushes = state.pushes.filter((item) => item.id !== id)
        } else {
          state.pushes.push({
            id: 2,
            kind: typeof body.kind === 'string' ? body.kind : 'group',
            target: typeof body.target === 'string' ? body.target : '',
            city: typeof body.city === 'string' ? body.city : '',
            clock: typeof body.clock === 'string' ? body.clock : '',
            last_date: '',
          })
        }
        return fulfillJson(route, { ok: true })
      }
      if (path === '/api/epic') {
        if (body.action === 'save') {
          if (typeof body.country === 'string') state.epic.country = body.country
          if (typeof body.poll_minutes === 'number') state.epic.poll_minutes = body.poll_minutes
          if (typeof body.push_enabled === 'boolean') state.epic.push_enabled = body.push_enabled
          if (typeof body.include_upcoming === 'boolean') {
            state.epic.include_upcoming = body.include_upcoming
          }
          if (typeof body.card_enabled === 'boolean') state.epic.card_enabled = body.card_enabled
        } else if (body.action === 'add') {
          state.epic.targets.push({
            kind: typeof body.kind === 'string' ? body.kind : '',
            id: typeof body.id === 'string' ? body.id : '',
          })
        } else if (body.action === 'delete') {
          state.epic.targets = state.epic.targets.filter(
            (target) => !(target.kind === body.kind && target.id === body.id),
          )
        }
        return fulfillJson(route, { ok: true })
      }
      if (path === '/api/bilibili/targets') {
        const bot = typeof body.bot === 'string' ? body.bot : ''
        const kind = typeof body.kind === 'string' ? body.kind : ''
        const target = typeof body.target === 'string' ? body.target : ''
        const value = `${bot}:${kind}:${target}`
        if (body.action === 'add' && !state.bili.targets.includes(value)) {
          state.bili.targets.push(value)
        } else if (body.action === 'remove') {
          state.bili.targets = state.bili.targets.filter((item) => item !== value)
        }
        return fulfillJson(route, { targets: state.bili.targets, restart_required: true })
      }
      if (path === '/api/disaster') {
        if (body.clear_jian_token === true) {
          state.disaster.sources.jian.token_configured = false
        }
        if (body.clear_eqsc_token === true) {
          state.disaster.sources.eqsc.token_configured = false
        }
        return fulfillJson(route, { ok: true })
      }
    }

    return fulfillJson(route, {})
  })
  await page.route('**/legacy*', async (route) => {
    return route.fulfill({
      contentType: 'text/html',
      body: '<!doctype html><html><body><div class="legacy-banner">旧版页面</div></body></html>',
    })
  })
  return {
    writes,
    jianTokenConfigured: () => state.disaster.sources.jian.token_configured,
  }
}

function collectPageErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  return errors
}

async function confirmWith(page: Page, name: string): Promise<void> {
  // Confirm dialogs are wider than the 390px project, so focus the action with
  // the keyboard after the focus trap has settled instead of clicking off-screen.
  const dialog = page.locator('.dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('button', { name: '取消' })).toBeFocused()
  const button = dialog.getByRole('button', { name })
  await button.focus()
  await page.keyboard.press('Enter')
}

test('subscriptions overview links to the management page', async ({ page }) => {
  await installMocks(page)
  await page.goto('/#/subscriptions')
  await expect(page.locator('[data-test=manage-weather]')).toHaveCount(0)
  await page.locator('[data-test=subscriptions-manage-link]').click()
  await expect(page).toHaveURL(/#\/subscriptions\/manage$/)
  await expect(page.locator('h1')).toHaveText('订阅管理')
  await expect(page.locator('[data-test=subscriptions-manage-page]')).toBeVisible()
})

test('management page loads all four write surfaces without secrets or overflow', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  await installMocks(page)
  await page.goto('/#/subscriptions/manage')

  await expect(page.locator('h1')).toHaveText('订阅管理')
  await expect(page.locator('[data-test=manage-weather-host]')).toHaveValue(
    'devapi.qweatherapi.com',
  )
  await expect(page.locator('[data-test=manage-weather-key]')).toHaveValue('')
  await expect(page.locator('[data-test=manage-weather-state]')).toContainText('已设置 API Key')
  await expect(page.locator('[data-test=manage-push-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-push-row]')).toContainText('群聊 12345')
  await expect(page.locator('[data-test=manage-epic-target-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-bili-summary]')).toContainText('1 个会话')
  await expect(page.locator('[data-test=manage-bili-target-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-bili-session]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-bili-sub]')).toContainText('476092297')
  await expect(page.locator('[data-test=manage-disaster-jian-token]')).toHaveValue('')
  await expect(page.locator('[data-test=manage-disaster]')).toContainText(
    '已配置；留空保持现有令牌',
  )
  await expect(page.locator('[data-test=manage-disaster-history-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-disaster-history-state]')).toContainText(
    '24h 2 条 / 推送 1',
  )

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('weather saves a secret once and push entries can be added and deleted', async ({ page }) => {
  const { writes } = await installMocks(page)
  await page.goto('/#/subscriptions/manage')
  await expect(page.locator('[data-test=manage-weather-host]')).toHaveValue(
    'devapi.qweatherapi.com',
  )

  await page.locator('[data-test=manage-weather-host]').fill('newapi.qweatherapi.com')
  await page.locator('[data-test=manage-weather-key]').fill('super-secret-key')
  await page.locator('[data-test=manage-weather-save]').click()
  await expect(page.locator('[data-test=manage-weather-key]')).toHaveValue('')
  await expect(page.locator('[data-test=manage-weather-state]')).toContainText('已设置 API Key')

  const weatherWrite = writes.find((write) => write.path === '/api/weather')
  expect(weatherWrite?.body).toEqual({
    host: 'newapi.qweatherapi.com',
    key: 'super-secret-key',
  })
  expect(weatherWrite?.csrf).toBe('csrf-token')
  await expect(page.locator('body')).not.toContainText('super-secret-key')

  await page.locator('[data-test=manage-push-target]').fill('54321')
  await page.locator('[data-test=manage-push-city]').fill('北京')
  await page.locator('[data-test=manage-push-clock]').fill('09:30')
  await page.locator('[data-test=manage-push-add]').click()
  await expect(page.locator('[data-test=manage-push-row]')).toHaveCount(2)
  const addWrite = writes.find(
    (write) => write.path === '/api/push' && write.body.action === undefined,
  )
  expect(addWrite?.body).toEqual({
    kind: 'group',
    target: '54321',
    city: '北京',
    clock: '09:30',
  })
  expect(addWrite?.csrf).toBe('csrf-token')

  await page
    .locator('[data-test=manage-push-row]')
    .first()
    .locator('[data-test=manage-push-delete]')
    .click()
  await confirmWith(page, '删除')
  await expect(page.locator('[data-test=manage-push-row]')).toHaveCount(1)
  const deleteWrite = writes.find(
    (write) => write.path === '/api/push' && write.body.action === 'delete',
  )
  expect(deleteWrite?.body).toEqual({ action: 'delete', id: 1 })
})

test('weather API detail errors are surfaced', async ({ page }) => {
  await installMocks(page, { weatherError: true })
  await page.goto('/#/subscriptions/manage')
  await page.locator('[data-test=manage-weather-host]').fill('bad.example.com')
  await page.locator('[data-test=manage-weather-save]').click()
  await expect(page.locator('[data-test=manage-weather-save-error]')).toContainText(
    'API Host 格式不正确',
  )
})

test('epic settings, targets and immediate push use the documented actions', async ({ page }) => {
  const { writes } = await installMocks(page)
  await page.goto('/#/subscriptions/manage')
  await expect(page.locator('[data-test=manage-epic-target-row]')).toHaveCount(1)

  await page.locator('[data-test=manage-epic-country] button').click()
  await page.getByRole('option', { name: '美区（US）' }).click()
  await page.locator('[data-test=manage-epic-poll]').fill('45')
  await page.locator('[data-test=manage-epic-push] input').uncheck()
  await page.locator('[data-test=manage-epic-save]').click()
  await expect(page.locator('.toast').filter({ hasText: 'Epic 设置已保存' })).toBeVisible()
  const saveWrite = writes.find(
    (write) => write.path === '/api/epic' && write.body.action === 'save',
  )
  expect(saveWrite?.body).toEqual({
    action: 'save',
    country: 'US',
    poll_minutes: 45,
    push_enabled: false,
    include_upcoming: true,
    card_enabled: true,
  })
  await expect(page.locator('[data-test=manage-epic-state]')).toContainText('1 个目标')

  await page.locator('[data-test=manage-epic-target]').fill('99999')
  await page.locator('[data-test=manage-epic-add]').click()
  await expect(page.locator('[data-test=manage-epic-target-row]')).toHaveCount(2)
  const addWrite = writes.find(
    (write) => write.path === '/api/epic' && write.body.action === 'add',
  )
  expect(addWrite?.body).toEqual({ action: 'add', kind: 'group', id: '99999' })

  await page
    .locator('[data-test=manage-epic-target-row]')
    .first()
    .locator('[data-test=manage-epic-target-delete]')
    .click()
  await confirmWith(page, '删除')
  await expect(page.locator('[data-test=manage-epic-target-row]')).toHaveCount(1)
  const deleteWrite = writes.find(
    (write) => write.path === '/api/epic' && write.body.action === 'delete',
  )
  expect(deleteWrite?.body).toEqual({ action: 'delete', kind: 'group', id: '12345' })

  await page.locator('[data-test=manage-epic-test]').click()
  await confirmWith(page, '立即推送')
  await expect(page.locator('[data-test=manage-epic-notice]')).toContainText('已请求立即推送')
  const testWrite = writes.find(
    (write) => write.path === '/api/epic' && write.body.action === 'test',
  )
  expect(testWrite?.body).toEqual({ action: 'test' })
})

test('bilibili targets can be added and removed with CSRF', async ({ page }) => {
  const { writes } = await installMocks(page)
  await page.goto('/#/subscriptions/manage')
  await expect(page.locator('[data-test=manage-bili-target-row]')).toHaveCount(1)

  await page.locator('[data-test=manage-bili-target-bot]').fill('10001')
  await page.locator('[data-test=manage-bili-target-kind] button').click()
  await page.getByRole('option', { name: '私聊' }).click()
  await page.locator('[data-test=manage-bili-target-id]').fill('30001')
  await page.locator('[data-test=manage-bili-target-add]').click()
  await expect(page.locator('[data-test=manage-bili-target-row]')).toHaveCount(2)
  const addWrite = writes.find(
    (write) => write.path === '/api/bilibili/targets' && write.body.action === 'add',
  )
  expect(addWrite?.body).toEqual({
    action: 'add',
    bot: '10001',
    kind: 'private',
    target: '30001',
  })
  expect(addWrite?.csrf).toBe('csrf-token')

  const addedRow = page
    .locator('[data-test=manage-bili-target-row]')
    .filter({ hasText: '私聊 30001' })
  await addedRow.locator('[data-test=manage-bili-target-remove]').click()
  await confirmWith(page, '移除')
  await expect(page.locator('[data-test=manage-bili-target-row]')).toHaveCount(1)
  const removeWrite = writes.find(
    (write) => write.path === '/api/bilibili/targets' && write.body.action === 'remove',
  )
  expect(removeWrite?.body).toEqual({
    action: 'remove',
    bot: '10001',
    kind: 'private',
    target: '30001',
  })
})

test('bilibili targets stay read-only when the environment overrides them', async ({ page }) => {
  await installMocks(page, { biliReadonly: true })
  await page.goto('/#/subscriptions/manage')
  await expect(page.locator('[data-test=manage-bili-readonly]')).toContainText(
    'BILI_TARGETS 由进程环境管理',
  )
  await expect(page.locator('[data-test=manage-bili-target-bot]')).toBeDisabled()
  await expect(page.locator('[data-test=manage-bili-target-id]')).toBeDisabled()
  await expect(page.locator('[data-test=manage-bili-target-add]')).toBeDisabled()
  await expect(page.locator('[data-test=manage-bili-target-remove]')).toHaveCount(0)
})

test('disaster config saves token clearing and reports history and render status', async ({ page }) => {
  const { writes, jianTokenConfigured } = await installMocks(page)
  await page.goto('/#/subscriptions/manage')
  await expect(page.locator('[data-test=manage-disaster-jian-token]')).toHaveValue('')
  await expect(page.locator('[data-test=manage-disaster-history-row]')).toHaveCount(1)

  await page.locator('[data-test=manage-disaster-jian-clear] input').check()
  await page.locator('[data-test=manage-disaster-eqsc-poll]').fill('180')
  await page.locator('[data-test=manage-disaster-province]').fill('浙江省')
  await page.locator('[data-test=manage-disaster-city]').fill('杭州市')
  await page.locator('[data-test=manage-disaster-weather-color] button').click()
  await page.getByRole('option', { name: '橙色' }).click()
  await page.locator('[data-test=manage-disaster-save]').click()
  await expect(page.locator('[data-test=manage-disaster-state]')).toContainText('已保存')

  const saveWrite = writes.find((write) => write.path === '/api/disaster')
  expect(saveWrite?.body).toEqual({
    enabled: true,
    sources: {
      jian: { enabled: true, token: '', token_expires_at: '2027-05-01' },
      eqsc: { enabled: true, token: '', token_expires_at: '', poll_seconds: 180 },
      earthquake_free: { enabled: true },
    },
    render: { enabled: true, timeout_seconds: 20 },
    local: {
      enabled: false,
      province: '浙江省',
      city: '杭州市',
      latitude: 0,
      longitude: 0,
    },
    push: { enabled: true, group_id: '', owner_id: '' },
    filters: {
      weather_min_color: '橙色',
      typhoon_max_distance_km: 1200,
      tsunami_min_level: '信息',
      earthquake_min_magnitude: 4.5,
      earthquake_max_distance_km: 1000,
    },
    clear_jian_token: true,
    clear_eqsc_token: false,
  })
  expect(saveWrite?.csrf).toBe('csrf-token')
  expect(jianTokenConfigured()).toBe(false)
  await expect(page.locator('[data-test=manage-disaster-jian-token]')).toHaveValue('')

  const historyResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/disaster/history') &&
      response.request().method() === 'GET',
  )
  await page.locator('[data-test=manage-disaster-history-refresh]').click()
  await historyResponse
  await expect(page.locator('[data-test=manage-disaster-history-row]')).toHaveCount(1)
  await expect(page.locator('[data-test=manage-disaster-history-row]')).toContainText(
    '暴雨红色预警',
  )

  await page.locator('[data-test=manage-disaster-render-check]').click()
  await expect(page.locator('[data-test=manage-disaster-render-status]')).toContainText(
    '离线：容器无响应',
  )
})
