import { expect, test, type Page } from '@playwright/test'
import { pluginSwitchCatalog } from './support/mock-api'

const pluginsSchema = {
  available: true,
  reason: null,
  version: 'sha256:test-version',
  plugins: [
    {
      id: 'quote_fix',
      label: '引用修复',
      description: '把 QQ 引用消息转成模型可读的纯文本。',
      editable: true,
      fields: {
        QUOTE_FIX: {
          type: 'bool',
          default: true,
          label: '引用回复修复',
          description: '把 QQ 引用消息转成模型可读的纯文本。',
          reload: 'restart',
        },
      },
    },
    {
      id: 'image_guard',
      label: '图片保护',
      description: '控制送入模型的图片尺寸与数量。',
      editable: true,
      fields: {
        IMAGE_MAX_SIDE: {
          type: 'int',
          default: 1024,
          label: '图片最长边',
          description: '压缩后的最长边像素。',
          min: 256,
          max: 4096,
          step: 64,
          reload: 'restart',
        },
      },
    },
    {
      id: 'name_guard',
      label: '昵称保护',
      description: '查询群名片或昵称时加超时。',
      editable: true,
      fields: {
        NAME_GUARD_TIMEOUT: {
          type: 'float',
          default: 1.5,
          label: '问名字超时（秒）',
          description: '最多等待多久。',
          min: 0.1,
          max: 30,
          step: 0.1,
          reload: 'restart',
        },
      },
    },
    {
      id: 'weather',
      label: '天气助手',
      description: '每日天气推送与查询。',
      editable: false,
      panel: '天气助手',
    },
    {
      id: 'reply_guard',
      label: '回复守卫',
      description: '旧版回复过滤。',
      editable: false,
      reason: '无可配置参数',
    },
  ],
}

type PluginMock = {
  switchBody: unknown
  restartCalls: number
  switchView: typeof pluginSwitchCatalog
}

async function mockPluginApi(page: Page, onboarded: boolean): Promise<PluginMock> {
  const state: PluginMock = {
    switchBody: null,
    restartCalls: 0,
    switchView: {
      ...structuredClone(pluginSwitchCatalog),
      onboarded,
      disabled: [],
    },
  }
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
    if (path === '/api/plugins/schema') {
      return route.fulfill({ json: pluginsSchema })
    }
    if (path === '/api/plugins/batch' && request.method() === 'POST') {
      return route.fulfill({
        json: {
          version: 'sha256:next-version',
          changed: { quote_fix: ['QUOTE_FIX'] },
          restart_required: true,
          backup: 'data/backups/env-test.bak',
        },
      })
    }
    if (path === '/api/plugins' && request.method() === 'GET') {
      return route.fulfill({ json: state.switchView })
    }
    if (path === '/api/plugins' && request.method() === 'POST') {
      state.switchBody = request.postDataJSON()
      const body = state.switchBody as { disabled?: string[]; onboarded?: boolean }
      state.switchView = {
        ...state.switchView,
        onboarded: body.onboarded === true,
        disabled: [...(body.disabled ?? [])].sort(),
      }
      return route.fulfill({
        json: {
          ...state.switchView,
          changed: true,
          restart_required: true,
          service: {
            service: 'gsuid_core',
            managed: true,
            backend: 'test',
            running: false,
          },
          warning: 'gsuid_core 外部服务状态未知，请手动确认。',
        },
      })
    }
    if (path === '/api/bot-restart' && request.method() === 'POST') {
      state.restartCalls += 1
      return route.fulfill({ json: { ok: true } })
    }
    return route.fulfill({ json: {} })
  })
  return state
}

test('plugin page edits schema fields and saves a batch', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await mockPluginApi(page, true)

  await page.goto('/#/tools/plugins')

  await expect(page.locator('h1')).toHaveCount(1)
  await expect(page.locator('h1')).toHaveText('插件管理')

  const quoteCard = page.locator('[data-test="plugin-card"][data-plugin="quote_fix"]')
  await expect(quoteCard).toBeVisible()
  await expect(quoteCard).toContainText('引用回复修复')

  const quoteSwitch = quoteCard.getByRole('switch', { name: '引用回复修复' })
  await expect(quoteSwitch).toBeChecked()

  const weather = page.locator('[data-test="plugin-readonly-weather"]')
  await expect(weather).toContainText('天气助手')
  await expect(weather).toContainText('由「天气助手」面板管理')

  const sideInput = page.locator('[data-test="plugin-input-image_guard-IMAGE_MAX_SIDE"]')
  await expect(sideInput).toHaveAttribute('type', 'number')
  await expect(sideInput).toHaveAttribute('min', '256')
  await expect(sideInput).toHaveAttribute('max', '4096')
  await expect(sideInput).toHaveAttribute('step', '64')
  await expect(page.locator('select')).toHaveCount(0)

  const save = page.locator('[data-test="plugins-save"]')
  await expect(save).toBeDisabled()

  await quoteSwitch.click()
  await expect(quoteSwitch).not.toBeChecked()
  await expect(save).toBeEnabled()

  const requestPromise = page.waitForRequest(
    (request) =>
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/plugins/batch',
  )
  await save.click()
  const request = await requestPromise
  const body = request.postDataJSON() as {
    version: string
    updates: Record<string, Record<string, unknown>>
  }
  expect(body.version).toBe('sha256:test-version')
  expect(body.updates).toEqual({ quote_fix: { QUOTE_FIX: false } })

  await expect(page.getByText('已保存 1 个参数：QUOTE_FIX')).toBeVisible()
  await expect(page.locator('[data-test="plugins-restart"]')).toContainText(
    '需要重启机器人后生效',
  )
  await expect(page.locator('[data-test="plugins-changed"]')).toContainText('QUOTE_FIX')
  await expect(save).toBeDisabled()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('plugin switches save disabled ids, show notices and request restart', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockPluginApi(page, false)

  await page.goto('/#/tools/plugins')

  const switchCard = page.locator('[data-test="plugins-switches"]')
  await expect(switchCard).toBeVisible()
  await expect(switchCard.locator('[data-test="plugins-onboarding"]')).toBeVisible()

  const coreSwitch = switchCard.getByRole('switch', { name: '消息入口与触发规则' })
  await expect(coreSwitch).toBeChecked()
  await expect(coreSwitch).toBeDisabled()

  const memeSwitch = switchCard.getByRole('switch', { name: '表情包', exact: true })
  await expect(memeSwitch).toBeChecked()
  await memeSwitch.click()
  await expect(memeSwitch).not.toBeChecked()

  const save = page.locator('[data-test="plugins-switch-save"]')
  await expect(save).toBeEnabled()
  await save.click()

  await expect.poll(() => state.switchBody).toEqual({ disabled: ['meme'], onboarded: true })
  await expect(page.locator('[data-test="plugins-onboarding"]')).toHaveCount(0)
  await expect(page.locator('[data-test="plugins-switch-notice"]')).toContainText(
    '需要重启机器人后生效',
  )
  await expect(page.locator('[data-test="plugins-switch-notice"]')).toContainText(
    'gsuid_core 服务已停止',
  )
  await expect(page.locator('[data-test="plugins-switch-warning"]')).toContainText(
    'gsuid_core 外部服务状态未知',
  )
  await expect(page.locator('[data-test="plugins-switch-restart"]')).toContainText(
    '需要重启机器人后生效',
  )

  await page.locator('[data-test="plugins-restart-now"]').click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: '确认重启' }).click()
  await expect.poll(() => state.restartCalls).toBe(1)
  await expect(page.getByText('重启请求已提交，Bot 正在重新启动')).toBeVisible()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('first-run guide saves onboarding and confirms restart', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockPluginApi(page, false)

  await page.goto('/#/tools/plugins')

  await page.locator('[data-test="plugins-finish-guide"]').click()
  await expect.poll(() => state.switchBody).toEqual({ disabled: [], onboarded: true })
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.locator('[data-test="plugins-switch-restart"]')).toBeVisible()

  await page.getByRole('button', { name: '确认重启' }).click()
  await expect.poll(() => state.restartCalls).toBe(1)
  await expect(page.getByText('重启请求已提交，Bot 正在重新启动')).toBeVisible()
  expect(pageErrors).toEqual([])
})
