import { expect, test } from '@playwright/test'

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

test('plugin page edits schema fields and saves a batch', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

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
    return route.fulfill({ json: {} })
  })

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
  await expect(page.locator('[data-test="plugins-switch-link"]')).toContainText('旧版管理')
  await expect(page.locator('[data-test="plugins-switch-link"] a')).toHaveAttribute(
    'href',
    '/legacy#plugins',
  )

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
