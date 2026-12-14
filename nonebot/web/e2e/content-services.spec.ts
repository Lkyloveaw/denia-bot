import { expect, test, type Page, type Route } from '@playwright/test'

type Handler = (route: Route, path: string, method: string) => Promise<boolean>

const meta = {
  version: 'test',
  package_version: 'test',
  build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
  features: { assistant: false, files: true, image_gen: false, tts: false },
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

test('sidebar marks subscriptions and parsers as v2 routes', async ({ page }) => {
  await mockApis(page)
  await page.goto('/#/overview')
  await expect(page.locator('h1')).toHaveText('概览')

  const subscriptions = page.locator('[data-route=subscriptions] a.nav-link')
  await expect(subscriptions).toHaveAttribute('href', '#/subscriptions')
  await expect(page.locator('[data-route=subscriptions] .nav-badge')).toHaveCount(0)

  const parsers = page.locator('[data-route=parsers] a.nav-link')
  await expect(parsers).toHaveAttribute('href', '#/parsers')
  await expect(page.locator('[data-route=parsers] .nav-badge')).toHaveCount(0)

  await page.goto('/#/tools/generate')
  await expect(page.getByRole('link', { name: '打开文件与文档' })).toHaveAttribute(
    'href',
    '#/tools/files',
  )
  await expect(page.getByRole('link', { name: '打开搜索' })).toHaveAttribute(
    'href',
    '#/tools/search',
  )
})

test('subscriptions page groups items and degrades the summary', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  await mockApis(page, async (route, path) => {
    if (path === '/api/subscriptions') {
      await route.fulfill({
        json: {
          items: [
            {
              id: '1700000000000-aaaaaaaaaaaa',
              kind: 'weather',
              scope: 'group:123456',
              enabled: true,
              next_due: '2026-12-12T08:00:00+08:00',
              last_delivery: '2026-12-11T08:00:00+08:00',
              failure: null,
              title: '北京天气推送',
              source_url: null,
            },
            {
              id: '1700000000001-bbbbbbbbbbbb',
              kind: 'bilibili',
              scope: 'group:123456',
              enabled: false,
              next_due: null,
              last_delivery: null,
              failure: 'Cookie 已过期',
              title: 'UP 主动态',
              source_url: 'https://space.bilibili.com/1',
            },
            {
              id: '1700000000002-cccccccccccc',
              kind: 'game_event',
              scope: 'group:123456',
              enabled: true,
              next_due: '2026-12-13T08:00:00+08:00',
              last_delivery: null,
              failure: null,
              title: '游戏活动推送',
              source_url: 'https://example.com/game-events',
            },
          ],
          errors: [{ kind: 'disaster', reason: '灾害配置暂不可用' }],
          generated_at: '2026-12-11T12:00:00+08:00',
        },
      })
      return true
    }
    if (path === '/api/subscriptions/summary') {
      await route.fulfill({
        json: {
          generated_at: '2026-12-11T12:00:00+08:00',
          model: null,
          bullets: ['要点一'],
          paragraph: '订阅摘要正文',
          fallback: true,
          error: '模型不可用',
          sources: [
            {
              id: '1700000000000-aaaaaaaaaaaa',
              kind: 'weather',
              title: '北京天气推送',
              source_url: null,
            },
          ],
          new_ids: [],
          baseline: false,
          cached: false,
          warning: null,
          items_truncated: false,
        },
      })
      return true
    }
    return false
  })

  await page.goto('/#/subscriptions')
  await expect(page.locator('h1')).toHaveText('订阅')
  await expect(page.locator('[data-test=subscriptions-page]')).toBeVisible()
  await expect(page.locator('[data-test=subscriptions-item]')).toHaveCount(3)
  await expect(page.locator('[data-test=subscriptions-degraded]')).toContainText('灾害预警')
  const gameSource = page.locator('[data-test=subscriptions-source]').last()
  await expect(gameSource).toHaveAttribute('href', 'https://example.com/game-events')
  await expect(gameSource).toHaveAttribute('rel', /noopener/)
  await expect(page.locator('[data-test=subscriptions-summary-bullets]')).toContainText('要点一')
  await expect(page.locator('[data-test=subscriptions-fallback]')).toContainText('模型不可用')
  expect(pageErrors).toEqual([])
})

test('files page lists uploads and previews text', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  const file = {
    id: '1700000000000-aaaaaaaaaaaa',
    name: 'notes.txt',
    kind: 'text',
    size: 2048,
    created_at: '2026-12-11T12:00:00+08:00',
    download_url: '/api/files/1700000000000-aaaaaaaaaaaa',
    previewable: true,
  }
  const document = {
    id: '1700000000001-bbbbbbbbbbbb',
    name: '报告.md',
    kind: 'markdown',
    size: 4096,
    created_at: '2026-12-11T12:00:00+08:00',
    download_url: '/api/documents/1700000000001-bbbbbbbbbbbb',
  }
  await mockApis(page, async (route, path) => {
    if (path === '/api/files') {
      await route.fulfill({
        json: {
          files: [file],
          formats: { read: [], generate: [] },
          retention_days: 30,
        },
      })
      return true
    }
    if (path === '/api/documents') {
      await route.fulfill({
        json: {
          documents: [document],
          formats: [
            { format: 'md', label: 'Markdown', available: true, reason: null },
          ],
          retention_days: 7,
        },
      })
      return true
    }
    if (path === `/api/files/${file.id}/preview`) {
      await route.fulfill({ json: { file, text: '预览内容', truncated: false } })
      return true
    }
    return false
  })

  await page.goto('/#/tools/files')
  await expect(page.locator('h1')).toHaveText('文件与文档')
  await expect(page.locator('[data-test=files-item]')).toHaveCount(1)
  await expect(page.locator('[data-test=documents-item]')).toHaveCount(1)
  await page.getByRole('button', { name: '预览' }).click()
  await expect(page.locator('[data-test=file-preview]')).toHaveText('预览内容')
  expect(pageErrors).toEqual([])
})

test('search page returns results and opens provenance', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  const result = {
    id: 'chunk-1',
    title: '达妮娅的生日',
    heading_path: '角色 > 生日',
    snippet: '生日是 6 月 1 日。',
    score: 0.92,
    source_id: 'doc-1',
    source_label: '本地知识库',
    source_url: 'https://example.com/dania',
    source_path: 'knowledge/dania.md',
    fetched_at: 1700000000,
    updated_at: 1700000100,
    category: '角色',
    media: { available: false, reason: '来源未提供图片或视频元数据' },
    provenance_href: '/api/search/source?id=chunk-1',
  }
  const source = {
    id: 'chunk-1',
    title: '达妮娅的生日',
    heading_path: '角色 > 生日',
    content: '生日是 6 月 1 日。',
    truncated: false,
    source_id: 'doc-1',
    source_label: '本地知识库',
    source_url: 'https://example.com/dania',
    source_path: 'knowledge/dania.md',
    fetched_at: 1700000000,
    updated_at: 1700000100,
    category: '角色',
    media: { available: false, reason: '来源未提供图片或视频元数据' },
    provenance: {
      backend: 'local',
      local_source: '本地知识库',
      original_url: 'https://example.com/dania',
      fetched_at: 1700000000,
      updated_at: 1700000100,
      note: '',
    },
  }
  await mockApis(page, async (route, path) => {
    if (path === '/api/search' && route.request().method() === 'GET') {
      await route.fulfill({
        json: {
          available: true,
          degraded: false,
          warnings: [],
          query: '生日',
          backend: 'local',
          source_count: 1,
          count: 1,
          results: [result],
          took_ms: 3.2,
          generated_at: 1700000200,
        },
      })
      return true
    }
    if (path === '/api/search/source') {
      await route.fulfill({ json: { available: true, source } })
      return true
    }
    return false
  })

  await page.goto('/#/tools/search')
  await expect(page.locator('h1')).toHaveText('搜索')
  await page.locator('[data-test=search-input]').fill('生日')
  await page.locator('[data-test=search-submit]').click()
  await expect(page.locator('[data-test=search-result]')).toHaveCount(1)
  await expect(page.locator('[data-test=search-snippet]')).toHaveText('生日是 6 月 1 日。')
  await page.locator('[data-test=search-source-open]').click()
  await expect(page.locator('[data-test=search-source-local]')).toHaveText('本地知识库')
  await expect(page.locator('[data-test=search-source-content]')).toContainText('6 月 1 日')
  expect(pageErrors).toEqual([])
})

test('parsers page renders platform proxies and disabled OAuth', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  let savedProxyBody: Record<string, unknown> | null = null
  const proxyPayload = {
    version: 'v1',
    supported: { general_proxy: true, platform_proxy: true },
    platform_proxy: { supported: true },
    effective_priority: ['platform_proxy', 'general_proxy', 'direct'],
    rules: [
      {
        priority: 1,
        source: 'platform_proxy',
        supported: true,
        detail: '平台独立代理优先',
      },
      {
        priority: 2,
        source: 'general_proxy',
        supported: true,
        detail: '回退通用代理',
      },
      {
        priority: 3,
        source: 'direct',
        supported: true,
        detail: '兜底直连',
      },
    ],
    general: { configured: true, valid: true, scheme: 'http', masked: 'http://***' },
    platforms: {
      bilibili: {
        use_proxy: false,
        proxy_configured: true,
        proxy_valid: true,
        proxy_masked: 'http://***',
        effective: 'direct',
        effective_priority: 3,
        source: 'direct',
        reason: '平台未启用代理，直连',
      },
    },
  }
  await mockApis(page, async (route, path, method) => {
    if (path === '/api/parser') {
      await route.fulfill({
        json: {
          version: 'v1',
          schema: {
            parsers_template: {
              templates: {
                bilibili: {
                  name: 'Bilibili解析器',
                  items: { cookies: {}, use_proxy: {}, proxy: {} },
                },
                xhs: { name: '小红书解析器', items: { cookies: {} } },
              },
            },
          },
          platforms: {
            bilibili: { enable: true, use_proxy: false, proxy: '' },
            xhs: { enable: false },
          },
          secrets: { 'bilibili.cookies': true, 'bilibili.proxy': true },
          summary: { enabled: 1, total: 2 },
        },
      })
      return true
    }
    if (path === '/api/parser/oauth') {
      await route.fulfill({
        json: {
          supported: false,
          configured: false,
          providers: [],
          methods: ['qrcode', 'cookies'],
          reason: '未配置 OAuth 登录',
        },
      })
      return true
    }
    if (path === '/api/parser/proxy' && method === 'POST') {
      savedProxyBody = route.request().postDataJSON() as Record<string, unknown>
      await route.fulfill({ json: { ok: true, version: 'v1', proxy: proxyPayload } })
      return true
    }
    if (path === '/api/parser/proxy') {
      await route.fulfill({ json: proxyPayload })
      return true
    }
    return false
  })

  await page.goto('/#/parsers')
  await expect(page.locator('h1')).toHaveText('解析与登录')
  await expect(page.locator('[data-test=parsers-page]')).toBeVisible()
  await expect(page.locator('[data-test=parser-tab-bilibili]')).toContainText('Bilibili')
  await expect(page.locator('[data-test=parser-credential-status]')).toContainText(
    '平台已启用',
  )
  await expect(page.locator('[data-test=parser-credential-status]')).toContainText(
    'Cookie 已配置',
  )
  await page.locator('[data-test=parser-tab-xhs]').click()
  await expect(page.locator('[data-test=parser-credential-status]')).toContainText(
    '平台未启用',
  )

  await expect(page.locator('[data-test=parser-proxy-general]')).toBeVisible()
  await expect(page.locator('[data-test=parser-proxy-rule-platform_proxy]')).toContainText(
    '平台独立代理',
  )
  await expect(
    page.locator('[data-test=parser-proxy-platform-masked-bilibili]'),
  ).toContainText('http://***')
  await expect(
    page.locator('[data-test=parser-proxy-platform-url-bilibili]'),
  ).toHaveAttribute('type', 'password')

  await page
    .locator('[data-test=parser-proxy-platform-url-bilibili]')
    .fill('http://platform-proxy.internal:8080')
  await page.locator('[data-test=parser-proxy-save]').click()
  await expect.poll(() => savedProxyBody).not.toBeNull()
  expect(savedProxyBody).toEqual({
    version: 'v1',
    platform_proxy: { bilibili: { proxy: 'http://platform-proxy.internal:8080' } },
  })
  await expect(page.locator('body')).not.toContainText('platform-proxy.internal')
  await expect(page.locator('body')).not.toContainText('http://127.0.0.1:7890')

  await expect(page.locator('[data-test=parser-oauth-status]')).toContainText(
    '未配置 OAuth 登录',
  )
  await expect(page.locator('[data-test=parser-oauth-disabled]')).toBeDisabled()
  expect(pageErrors).toEqual([])
})
