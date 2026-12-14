import { expect, test, type Page, type Route } from '@playwright/test'

type Handler = (route: Route, path: string, method: string) => Promise<boolean> | boolean

const meta = {
  version: 'test',
  package_version: 'test',
  build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
  features: { assistant: false, files: false, image_gen: false, tts: false },
}

function rendererPayload(overrides: Record<string, unknown> = {}) {
  return {
    url: 'http://127.0.0.1:3100',
    source: 'shared',
    editable: true,
    status: {
      ok: true,
      ready: true,
      deployment: 'container',
      renders: 12,
      failures: 1,
    },
    ...overrides,
  }
}

function rebuildPayload(overrides: Record<string, unknown> = {}) {
  return {
    configured: true,
    provider: 'SiliconFlow',
    model: 'BAAI/bge-m3',
    active_index: 'rag/index-siliconflow',
    service: 'qqbot-rag-cloud',
    sources: [
      { name: 'knowledge/faq.md', bytes: 2048, kind: 'knowledge' },
      {
        name: 'rag/imports/character-profiles-test/chunks.jsonl',
        bytes: 4096,
        kind: 'profile',
        chunks: 26,
      },
    ],
    knowledge_count: 1,
    profile_count: 26,
    rebuild: { state: 'idle', message: '尚未重建' },
    ...overrides,
  }
}

async function mockApis(page: Page, handler: Handler = async () => false): Promise<void> {
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') return route.fulfill({ json: meta })
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (await handler(route, path, request.method())) return
    return route.fulfill({ json: {} })
  })
}

function collectPageErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  return errors
}

const embeddingHandlers =
  (configured: () => boolean, rebuild: () => Record<string, unknown>): Handler =>
  async (route, path, method) => {
    if (path === '/api/embedding' && method === 'GET') {
      await route.fulfill({
        json: { configured: configured(), provider: 'SiliconFlow', model: 'BAAI/bge-m3' },
      })
      return true
    }
    if (path === '/api/embedding/rebuild' && method === 'GET') {
      await route.fulfill({ json: rebuildPayload({ configured: configured(), rebuild: rebuild() }) })
      return true
    }
    return false
  }

test('status page links to the services page', async ({ page }) => {
  await mockApis(page, async (route, path) => {
    if (path === '/api/bot-status') {
      await route.fulfill({
        json: { bot: { state: 'ready', connected: true }, restart: { available: true } },
      })
      return true
    }
    if (path === '/api/status/overview') {
      await route.fulfill({ json: { enabled: false } })
      return true
    }
    return false
  })

  await page.goto('/#/status')
  const link = page.locator('[data-test=status-services-link]')
  await expect(link).toHaveAttribute('href', '#/tools/services')
  await link.click()
  await expect(page).toHaveURL(/#\/tools\/services$/)
  await expect(page.locator('h1')).toHaveText('渲染与知识库')
})

test('renderer status loads and saves a new address with CSRF', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  let postedUrl = ''
  await mockApis(page, async (route, path, method) => {
    if (path === '/api/renderer' && method === 'GET') {
      const url = postedUrl || 'http://127.0.0.1:3100'
      await route.fulfill({
        json: rendererPayload({
          url,
          status: {
            ok: true,
            ready: true,
            deployment: 'container',
            renders: postedUrl ? 13 : 12,
            failures: 1,
          },
        }),
      })
      return true
    }
    if (path === '/api/renderer' && method === 'POST') {
      const body: unknown = route.request().postDataJSON()
      postedUrl =
        typeof body === 'object' && body !== null && 'url' in body && typeof body.url === 'string'
          ? body.url
          : ''
      await route.fulfill({ json: { url: postedUrl, source: 'shared', editable: true } })
      return true
    }
    return embeddingHandlers(
      () => true,
      () => ({ state: 'idle', message: '尚未重建' }),
    )(route, path, method)
  })

  await page.goto('/#/tools/services')
  await expect(page.locator('h1')).toHaveText('渲染与知识库')

  const section = page.locator('[data-test=renderer-section]')
  await expect(section.locator('[data-test=renderer-ready]')).toContainText('就绪')
  await expect(section.locator('[data-test=renderer-deployment]')).toContainText('Docker 容器')
  await expect(section.locator('[data-test=renderer-renders]')).toContainText('12')
  await expect(section.locator('[data-test=renderer-failures]')).toContainText('1')
  await expect(section.locator('[data-test=renderer-source]')).toContainText('共享配置')
  await expect(section.locator('[data-test=renderer-readonly]')).toHaveCount(0)

  const input = section.locator('[data-test=renderer-url]')
  await expect(input).toBeEnabled()
  await input.fill('http://127.0.0.1:3199')

  const requestPromise = page.waitForRequest(
    (request) =>
      request.method() === 'POST' && new URL(request.url()).pathname === '/api/renderer',
  )
  await section.locator('[data-test=renderer-save]').click()
  const request = await requestPromise
  expect(request.postDataJSON()).toEqual({ url: 'http://127.0.0.1:3199' })
  expect(request.headers()['x-csrf-token']).toBe('csrf-token')

  await expect(page.getByText('渲染地址已保存')).toBeVisible()
  await expect(input).toHaveValue('http://127.0.0.1:3199')
  await expect(section.locator('[data-test=renderer-renders]')).toContainText('13')

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('renderer is read-only and still checkable when managed by the environment', async ({
  page,
}) => {
  const pageErrors = collectPageErrors(page)
  let rendererCalls = 0
  await mockApis(page, async (route, path, method) => {
    if (path === '/api/renderer' && method === 'GET') {
      rendererCalls += 1
      await route.fulfill({
        json: rendererPayload({
          url: 'http://127.0.0.1:3000',
          source: 'environment',
          editable: false,
          status:
            rendererCalls === 1
              ? { ok: true, ready: false, deployment: '', renders: 3, failures: 0 }
              : { ok: true, ready: true, deployment: 'container', renders: 4, failures: 0 },
        }),
      })
      return true
    }
    return embeddingHandlers(
      () => true,
      () => ({ state: 'idle', message: '尚未重建' }),
    )(route, path, method)
  })

  await page.goto('/#/tools/services')
  const section = page.locator('[data-test=renderer-section]')
  await expect(section.locator('[data-test=renderer-readonly]')).toContainText('QQBOT_RENDER_URL')
  await expect(section.locator('[data-test=renderer-source]')).toContainText('由进程环境管理')
  const input = section.locator('[data-test=renderer-url]')
  await expect(input).toBeDisabled()
  await expect(section.locator('[data-test=renderer-save]')).toBeDisabled()
  await expect(section.locator('[data-test=renderer-ready]')).toContainText('未就绪')

  await section.locator('[data-test=renderer-check]').click()
  await expect(section.locator('[data-test=renderer-ready]')).not.toContainText('未就绪')
  await expect(section.locator('[data-test=renderer-ready]')).toContainText('就绪')
  await expect(section.locator('[data-test=renderer-deployment]')).toContainText('Docker 容器')
  await expect(section.locator('[data-test=renderer-renders]')).toContainText('4')

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('embedding key saves write-only and rebuild requires confirmation', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  const key = 'sk-test-1234567890'
  let configured = false
  let rebuildStarted = false
  let keyBody: Record<string, unknown> | null = null
  let keyCsrf = ''

  await mockApis(page, async (route, path, method) => {
    if (path === '/api/renderer') {
      await route.fulfill({ json: rendererPayload() })
      return true
    }
    if (path === '/api/embedding' && method === 'POST') {
      keyBody = route.request().postDataJSON() as Record<string, unknown>
      keyCsrf = route.request().headers()['x-csrf-token'] ?? ''
      configured = true
      await route.fulfill({ json: { ok: true, configured: true } })
      return true
    }
    if (path === '/api/embedding/rebuild' && method === 'POST') {
      rebuildStarted = true
      await route.fulfill({
        json: {
          ok: true,
          rebuild: { state: 'running', message: '正在编码', done: 0, total: 10 },
        },
      })
      return true
    }
    return embeddingHandlers(
      () => configured,
      () =>
        rebuildStarted
          ? { state: 'running', message: '正在编码', done: 2, total: 10 }
          : { state: 'idle', message: '尚未重建' },
    )(route, path, method)
  })

  await page.goto('/#/tools/services')
  const state = page.locator('[data-test=embedding-state]')
  await expect(state).toContainText('未配置')

  const rebuildButton = page.locator('[data-test=embedding-rebuild-button]')
  await expect(rebuildButton).toBeDisabled()

  const keyInput = page.locator('[data-test=embedding-key]')
  await expect(keyInput).toHaveAttribute('type', 'password')
  await keyInput.fill('not-a-key')
  await page.locator('[data-test=embedding-save]').click()
  await expect(page.locator('[data-test=embedding-save-error]')).toContainText('格式无效')
  expect(keyBody).toBeNull()

  await keyInput.fill(key)
  await page.locator('[data-test=embedding-save]').click()
  await expect(state).toContainText('已配置 · SiliconFlow · BAAI/bge-m3')
  await expect(page.locator('[data-test=embedding-save-notice]')).toContainText('不会回显')
  expect(keyBody).toEqual({ api_key: key })
  expect(keyCsrf).toBe('csrf-token')
  await expect(keyInput).toHaveValue('')
  const html = await page.locator('[data-test=services-page]').evaluate((element) => element.outerHTML)
  expect(html).not.toContain(key)

  await expect(rebuildButton).toBeEnabled()
  await rebuildButton.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('确认重建 RAG 索引')
  await expect(dialog).toContainText('knowledge/faq.md')

  const startRequest = page.waitForRequest(
    (request) =>
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/embedding/rebuild',
  )
  await dialog.getByRole('button', { name: '开始重建' }).click()
  const start = await startRequest
  expect(start.postDataJSON()).toEqual({ confirm: true })
  expect(start.headers()['x-csrf-token']).toBe('csrf-token')

  const rebuildState = page.locator('[data-test=embedding-rebuild-state]')
  await expect(rebuildState).toContainText('重建中')
  await expect(rebuildState).toContainText('2/10')
  await expect(rebuildButton).toBeDisabled()
  await expect(page.getByText('RAG 索引重建任务已启动')).toBeVisible()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('rebuild 409 is surfaced and the button recovers', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  let postAttempts = 0
  await mockApis(page, async (route, path, method) => {
    if (path === '/api/renderer') {
      await route.fulfill({ json: rendererPayload() })
      return true
    }
    if (path === '/api/embedding/rebuild' && method === 'POST') {
      postAttempts += 1
      await route.fulfill({
        status: 409,
        json: { detail: '已有 RAG 索引重建任务在运行' },
      })
      return true
    }
    return embeddingHandlers(
      () => true,
      () => ({ state: 'idle', message: '尚未重建' }),
    )(route, path, method)
  })

  await page.goto('/#/tools/services')
  const rebuildButton = page.locator('[data-test=embedding-rebuild-button]')
  await expect(rebuildButton).toBeEnabled()
  await expect(page.locator('[data-test=embedding-sources] [data-test=embedding-source]')).toHaveCount(
    2,
  )
  await expect(page.locator('[data-test=embedding-active-index]')).toContainText(
    'rag/index-siliconflow',
  )

  await rebuildButton.click()
  await page.getByRole('dialog').getByRole('button', { name: '开始重建' }).click()
  await expect(page.locator('[data-test=embedding-rebuild-error]')).toContainText(
    '已有 RAG 索引重建任务在运行',
  )
  expect(postAttempts).toBe(1)
  await expect(rebuildButton).toBeEnabled()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('rebuild running state shows progress and disables start', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  await mockApis(page, async (route, path, method) => {
    if (path === '/api/renderer') {
      await route.fulfill({ json: rendererPayload() })
      return true
    }
    return embeddingHandlers(
      () => true,
      () => ({ state: 'running', message: '正在编码', done: 3, total: 10 }),
    )(route, path, method)
  })

  await page.goto('/#/tools/services')
  const state = page.locator('[data-test=embedding-rebuild-state]')
  await expect(state).toContainText('重建中')
  await expect(state).toContainText('3/10')
  await expect(page.locator('[data-test=embedding-rebuild-progress]')).toBeVisible()
  await expect(page.locator('[data-test=embedding-rebuild-pill]')).toContainText('重建中')
  await expect(page.locator('[data-test=embedding-rebuild-button]')).toBeDisabled()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})
