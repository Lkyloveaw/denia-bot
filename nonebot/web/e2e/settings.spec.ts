import { expect, test } from '@playwright/test'
import type { Page, Route } from '@playwright/test'

const presetConfig = {
  mode: 'light',
  skin: 'scandi',
  style: 'large',
  background: { kind: 'preset', preset: 'forest', value: '', scope: 'full' },
  misc: { radius: 6, sidebarLayout: 'line', iconColor: 'black' },
}

async function installBaseRoutes(
  page: Page,
  onPassword: (route: Route) => Promise<unknown>,
): Promise<void> {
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
    if (path === '/api/theme/presets' && request.method() === 'GET') {
      return route.fulfill({
        json: {
          presets: [{ name: '测试预设', builtin: false, config: presetConfig }],
          names: ['测试预设'],
          count: 1,
          max: 50,
          invalid: [],
        },
      })
    }
    if (path === '/api/password') return onPassword(route)
    return route.fulfill({ json: {} })
  })
  // Vite dev serves modules under /src/...; keep the mock globs from
  // swallowing them (including /src/router/legacy-hash.ts) without a build.
  await page.route('**/src/**', (route) => route.continue())
}

test('password form validates locally, shows server detail and redirects to login', async ({
  page,
}) => {
  const posts: unknown[] = []
  let status = 200

  await installBaseRoutes(page, async (route) => {
    posts.push(route.request().postDataJSON())
    if (status === 409) {
      return route.fulfill({ status: 409, json: { detail: '请先完成首次密码设置' } })
    }
    return route.fulfill({ json: { ok: true } })
  })

  await page.goto('/#/settings')
  await expect(page.locator('h1')).toHaveText('安全与外观')
  await expect(page.locator('[data-test=settings-page]')).toBeVisible()

  const password = page.locator('[data-test=password-new]')
  const confirmation = page.locator('[data-test=password-confirm]')
  const submit = page.getByRole('button', { name: '修改密码' })
  const error = page.locator('[data-test=password-error]')

  await password.fill('short')
  await confirmation.fill('short')
  await submit.click()
  await expect(error).toHaveText('密码长度须为 12 到 256 位')
  expect(posts).toEqual([])

  await password.fill('new-password-123')
  await confirmation.fill('different-password-1')
  await submit.click()
  await expect(error).toHaveText('两次输入的密码不一致')
  expect(posts).toEqual([])

  status = 409
  await confirmation.fill('new-password-123')
  await submit.click()
  await expect(error).toHaveText('请先完成首次密码设置')
  expect(posts).toEqual([{ password: 'new-password-123' }])

  status = 200
  await submit.click()
  await expect(page.getByText('密码已修改，请使用新密码登录')).toBeVisible()
  await expect(page).toHaveURL(/\/#\/login$/)
  await expect(page.locator('h1')).toHaveText('欢迎回来')
  expect(posts).toHaveLength(2)
})

test('appearance controls apply and persist skins, background, radius and presets', async ({
  page,
}) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const saves: unknown[] = []
  const applies: unknown[] = []
  const deletes: unknown[] = []
  let uploadCsrf = ''
  let uploadType = ''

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
    if (path === '/api/theme/presets' && request.method() === 'GET') {
      return route.fulfill({
        json: {
          presets: [
            { name: '测试预设', builtin: false, config: presetConfig },
            {
              name: '暖纸默认',
              builtin: true,
              config: {
                mode: 'system',
                skin: 'default',
                style: 'comfortable',
                background: { kind: 'none', preset: 'paper', value: '', scope: 'hero' },
                misc: { radius: null, sidebarLayout: 'docked', iconColor: 'colored' },
              },
            },
          ],
          names: ['测试预设', '暖纸默认'],
          count: 2,
          max: 50,
          invalid: [],
        },
      })
    }
    if (path === '/api/theme/presets' && request.method() === 'POST') {
      saves.push(request.postDataJSON())
      return route.fulfill({ json: { name: '我的外观', builtin: false } })
    }
    if (path === '/api/theme/presets/apply') {
      applies.push(request.postDataJSON())
      return route.fulfill({ json: { name: '测试预设', builtin: false, config: presetConfig } })
    }
    if (path === '/api/theme/presets/delete') {
      deletes.push(request.postDataJSON())
      return route.fulfill({ json: { name: '测试预设', builtin: false } })
    }
    if (path === '/api/appearance/background' && request.method() === 'POST') {
      uploadCsrf = request.headers()['x-csrf-token'] ?? ''
      uploadType = request.headers()['content-type'] ?? ''
      return route.fulfill({
        json: {
          url: '/api/appearance/background/1700000000-0123abcd.png',
          name: '1700000000-0123abcd.png',
        },
      })
    }
    if (path.startsWith('/api/appearance/background/')) {
      return route.fulfill({ contentType: 'image/png', body: Buffer.from('') })
    }
    return route.fulfill({ json: {} })
  })
  await page.route('**/src/**', (route) => route.continue())

  await page.goto('/#/settings')
  await expect(page.locator('h1')).toHaveText('安全与外观')
  const html = page.locator('html')

  await page.getByRole('button', { name: '暗黑学院' }).click()
  await expect(html).toHaveAttribute('data-skin', 'academia')

  await page.getByRole('button', { name: '紧凑', exact: true }).click()
  await expect(html).toHaveAttribute('data-style', 'compact')

  await page.getByRole('button', { name: '悬浮卡片', exact: true }).click()
  await expect(html).toHaveAttribute('data-sidebar-layout', 'floating')

  await page.getByRole('button', { name: '白色', exact: true }).click()
  await expect(html).toHaveAttribute('data-icon-color', 'white')

  const radius = page.locator('[data-test=radius-input]')
  await radius.fill('18')
  await radius.blur()
  await expect
    .poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--r-12')))
    .toBe('18px')

  await page.getByRole('button', { name: '背景预设' }).click()
  await page.getByRole('option', { name: '夜航' }).click()
  await expect(html).toHaveAttribute('data-bg', 'preset')
  await expect(html).toHaveAttribute('data-bg-preset', 'night')

  await page.locator('[data-test=background-url]').fill('https://example.test/bg.png')
  await page.locator('[data-test=background-url-apply]').click()
  await expect(html).toHaveAttribute('data-bg', 'url')
  await expect
    .poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--app-bg')))
    .toContain('https://example.test/bg.png')

  await page
    .locator('[data-test=background-file]')
    .setInputFiles({ name: 'bg.png', mimeType: 'image/png', buffer: Buffer.from('png') })
  await page.locator('[data-test=background-upload]').click()
  await expect(html).toHaveAttribute('data-bg', 'upload')
  await expect
    .poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--app-bg')))
    .toContain('/api/appearance/background/1700000000-0123abcd.png')
  expect(uploadCsrf).toBe('csrf-token')
  expect(uploadType).toBe('image/png')

  await page.locator('[data-test=background-reset]').click()
  await expect(html).toHaveAttribute('data-bg', 'none')

  await page.locator('[data-test="preset-apply-测试预设"]').click()
  await expect(html).toHaveAttribute('data-skin', 'scandi')
  expect(applies).toEqual([{ name: '测试预设' }])
  await expect(html).toHaveAttribute('data-style', 'large')
  await expect(html).toHaveAttribute('data-theme', 'light')
  await expect(html).toHaveAttribute('data-sidebar-layout', 'line')
  await expect(html).toHaveAttribute('data-icon-color', 'black')
  await expect(html).toHaveAttribute('data-bg', 'preset')
  await expect(html).toHaveAttribute('data-bg-preset', 'forest')
  await expect
    .poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--r-12')))
    .toBe('6px')

  await page.locator('[data-test=preset-name]').fill('我的外观')
  await page.locator('[data-test=preset-save]').click()
  await expect(page.locator('[data-test=preset-status]')).toContainText('已保存「我的外观」')
  expect(saves).toEqual([
    {
      name: '我的外观',
      overwrite: false,
      config: {
        mode: 'light',
        skin: 'scandi',
        style: 'large',
        background: { kind: 'preset', preset: 'forest', value: '', scope: 'full' },
        misc: { radius: 6, sidebarLayout: 'line', iconColor: 'black' },
      },
    },
  ])

  await page.locator('[data-test="preset-delete-测试预设"]').click()
  const dialog = page.getByRole('dialog', { name: '删除主题预设' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: '删除' }).click()
  await expect(page.locator('[data-test=preset-status]')).toContainText('已删除「测试预设」')
  expect(deletes).toEqual([{ name: '测试预设' }])

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})
