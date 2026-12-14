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

test('parsers page imports Bilibili credentials by paste', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  let cookieConfigured = false
  let parserLoads = 0
  const importBodies: Array<Record<string, unknown>> = []
  const cookieHeader = 'SESSDATA=header-sess; bili_jct=header-jct; DedeUserID=123456'
  const jsonObject = '{"SESSDATA":"json-sess","bili_jct":"json-jct","DedeUserID":"654321"}'
  const jsonArray =
    '[{"name":"SESSDATA","value":"array-sess"},' +
    '{"name":"bili_jct","value":"array-jct"},' +
    '{"name":"DedeUserID","value":"123456"}]'
  const oversized = 'x'.repeat(32 * 1024 + 1)

  const parserPayload = () => ({
    version: 'v1',
    schema: {
      parsers_template: {
        templates: {
          bilibili: {
            name: 'Bilibili解析器',
            items: { cookies: {}, use_proxy: {}, proxy: {} },
          },
        },
      },
    },
    platforms: { bilibili: { enable: true, use_proxy: false, proxy: '' } },
    secrets: { 'bilibili.cookies': cookieConfigured, 'bilibili.proxy': false },
    summary: { enabled: 1, total: 1 },
  })
  const successPayload = {
    ok: true,
    platform: 'bilibili',
    secrets: { 'bilibili.cookies': true },
    count: 3,
    cookie_file_written: true,
    credential_written: true,
    message: 'B 站 Cookie 已导入（3 条）',
  }

  await mockApis(page, async (route, path, method) => {
    if (path === '/api/parser' && method === 'GET') {
      parserLoads += 1
      await route.fulfill({ json: parserPayload() })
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
    if (path === '/api/parser/proxy') {
      await route.fulfill({ json: {} })
      return true
    }
    if (path === '/api/parser/bilibili/cookies' && method === 'POST') {
      const body = route.request().postDataJSON() as Record<string, unknown>
      importBodies.push(body)
      const raw = typeof body.cookies === 'string' ? body.cookies : ''
      if (raw === cookieHeader || raw === jsonObject || raw === jsonArray) {
        cookieConfigured = true
        await route.fulfill({ json: successPayload })
        return true
      }
      if (raw === '{not json') {
        await route.fulfill({ status: 400, json: { detail: 'JSON 格式无效' } })
        return true
      }
      if (raw === '{"SESSDATA":"only-sess"}') {
        await route.fulfill({
          status: 400,
          json: { detail: '缺少 Cookie 字段：bili_jct' },
        })
        return true
      }
      await route.fulfill({ status: 400, json: { detail: '测试未识别的 Cookie 内容' } })
      return true
    }
    return false
  })

  await page.goto('/#/parsers')
  await expect(page.locator('h1')).toHaveText('解析与登录')
  await expect(page.locator('[data-test=parser-bili-paste]')).toBeVisible()
  await expect(page.locator('[data-test=parser-bili-paste]')).toContainText(
    '粘贴导入 Cookie / JSON',
  )
  await expect(page.locator('[data-test=parser-bili-qr-start]')).toBeVisible()
  await expect(page.locator('[data-test=parser-dropzone]')).toBeVisible()
  const input = page.locator('[data-test=parser-bili-paste-input]')
  const importButton = page.locator('[data-test=parser-bili-paste-import]')
  const status = page.locator('[data-test=parser-bili-paste-status]')
  const error = page.locator('[data-test=parser-bili-paste-error]')
  const credentialStatus = page.locator('[data-test=parser-credential-status]')

  await expect(importButton).toBeDisabled()
  await expect(credentialStatus).toContainText('Cookie 未配置')

  await input.fill(oversized)
  await expect(importButton).toBeEnabled()
  await importButton.click()
  await expect(error).toContainText('32 KiB')
  await expect(input).toHaveValue(oversized)
  expect(importBodies).toHaveLength(0)

  await input.fill(cookieHeader)
  await importButton.click()
  await expect(status).toContainText('B 站 Cookie 已导入（3 条）')
  await expect(status).toContainText('热加载')
  await expect(status).toContainText('无需重启')
  await expect(input).toHaveValue('')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  await expect.poll(() => parserLoads).toBe(2)
  expect(importBodies[0]).toEqual({ cookies: cookieHeader })
  await expect(status).not.toContainText('header-sess')
  await expect(page.locator('body')).not.toContainText('header-sess')

  const loadsAfterSuccess = parserLoads
  await input.fill('{not json')
  await importButton.click()
  await expect(error).toHaveText('JSON 格式无效')
  await expect(input).toHaveValue('{not json')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  expect(parserLoads).toBe(loadsAfterSuccess)

  const missingField = '{"SESSDATA":"only-sess"}'
  await input.fill(missingField)
  await importButton.click()
  await expect(error).toHaveText('缺少 Cookie 字段：bili_jct')
  await expect(input).toHaveValue(missingField)
  await expect(error).not.toContainText('only-sess')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  expect(parserLoads).toBe(loadsAfterSuccess)

  await input.fill(jsonObject)
  await importButton.click()
  await expect(status).toContainText('B 站 Cookie 已导入（3 条）')
  await expect(status).toContainText('热加载')
  await expect(input).toHaveValue('')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  await expect.poll(() => parserLoads).toBe(3)
  await expect(error).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText('json-sess')

  await input.fill(jsonArray)
  await importButton.click()
  await expect(status).toContainText('B 站 Cookie 已导入（3 条）')
  await expect(status).toContainText('热加载')
  await expect(status).toContainText('无需重启')
  await expect(input).toHaveValue('')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  await expect.poll(() => parserLoads).toBe(4)
  expect(importBodies).toEqual([
    { cookies: cookieHeader },
    { cookies: '{not json' },
    { cookies: missingField },
    { cookies: jsonObject },
    { cookies: jsonArray },
  ])
  await expect(page.locator('body')).not.toContainText('array-sess')
  expect(pageErrors).toEqual([])
})

test('parsers page imports Xiaohongshu cookies by paste', async ({ page }) => {
  const pageErrors = collectPageErrors(page)
  let xhsCookieConfigured = false
  let parserLoads = 0
  const importBodies: Array<Record<string, unknown>> = []
  const cookieHeader = 'web_session=header-session; a1=header-a1; webId=header-web-id'
  const oversized = 'web_session=' + 'x'.repeat(32 * 1024 + 1)

  const parserPayload = () => ({
    version: 'v1',
    schema: {
      parsers_template: {
        templates: {
          xhs: { name: '小红书解析器', items: { cookies: {} } },
        },
      },
    },
    platforms: { xhs: { enable: true } },
    secrets: { 'xhs.cookies': xhsCookieConfigured },
    summary: { enabled: 1, total: 1 },
  })
  const successPayload = {
    ok: true,
    platform: 'xhs',
    secrets: { 'xhs.cookies': true },
    count: 3,
    file_written: true,
    message: '小红书 Cookie 已导入（3 条）',
  }

  await mockApis(page, async (route, path, method) => {
    if (path === '/api/parser' && method === 'GET') {
      parserLoads += 1
      await route.fulfill({ json: parserPayload() })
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
    if (path === '/api/parser/proxy') {
      await route.fulfill({ json: {} })
      return true
    }
    if (path === '/api/parser/cookies' && method === 'POST') {
      const body = route.request().postDataJSON() as Record<string, unknown>
      importBodies.push(body)
      const raw = typeof body.cookies === 'string' ? body.cookies : ''
      if (body.platform === 'xhs' && raw === cookieHeader) {
        xhsCookieConfigured = true
        await route.fulfill({ json: successPayload })
        return true
      }
      if (raw === '') {
        await route.fulfill({
          status: 400,
          json: { detail: '请粘贴 Cookie 或导入 cookies.txt' },
        })
        return true
      }
      if (raw === 'not-a-cookie') {
        await route.fulfill({
          status: 400,
          json: { detail: 'Cookie 片段缺少 =：not-a-cookie' },
        })
        return true
      }
      await route.fulfill({ status: 400, json: { detail: '测试未识别的 Cookie 内容' } })
      return true
    }
    return false
  })

  await page.goto('/#/parsers')
  await expect(page.locator('h1')).toHaveText('解析与登录')
  await expect(page.locator('[data-test=parser-xhs-paste]')).toBeVisible()
  await expect(page.locator('[data-test=parser-xhs-paste]')).toContainText(
    'Cookie 请求头',
  )
  await expect(page.locator('[data-test=parser-xhs-paste]')).toContainText('cookies.txt')
  await expect(page.locator('[data-test=parser-xhs-paste]')).toContainText('不支持 JSON')
  await expect(page.locator('[data-test=parser-xhs-qr-start]')).toBeVisible()
  await expect(page.locator('[data-test=parser-tab-xhs]')).toContainText('小红书')

  const input = page.locator('[data-test=parser-xhs-paste-input]')
  const importButton = page.locator('[data-test=parser-xhs-paste-import]')
  const status = page.locator('[data-test=parser-xhs-paste-status]')
  const error = page.locator('[data-test=parser-xhs-paste-error]')
  const credentialStatus = page.locator('[data-test=parser-credential-status]')

  await expect(importButton).toBeDisabled()
  await expect(credentialStatus).toContainText('Cookie 未配置')

  await input.fill(oversized)
  await expect(importButton).toBeEnabled()
  await importButton.click()
  await expect(error).toContainText('32 KiB')
  await expect(input).toHaveValue(oversized)
  expect(importBodies).toHaveLength(0)

  await input.fill(cookieHeader)
  await importButton.click()
  await expect(status).toContainText('小红书 Cookie 已导入（3 条）')
  await expect(status).toContainText('热加载')
  await expect(status).toContainText('无需重启')
  await expect(input).toHaveValue('')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  await expect.poll(() => parserLoads).toBe(2)
  expect(importBodies[0]).toEqual({ platform: 'xhs', cookies: cookieHeader })
  await expect(status).not.toContainText('header-session')
  await expect(page.locator('body')).not.toContainText('header-session')
  await expect(page.locator('body')).not.toContainText('header-a1')
  await expect(page.locator('body')).not.toContainText('header-web-id')

  const loadsAfterSuccess = parserLoads
  await input.fill('not-a-cookie')
  await importButton.click()
  await expect(error).toHaveText('Cookie 片段缺少 =：not-a-cookie')
  await expect(input).toHaveValue('not-a-cookie')
  await expect(credentialStatus).toContainText('Cookie 已配置')
  expect(parserLoads).toBe(loadsAfterSuccess)
  expect(importBodies[1]).toEqual({ platform: 'xhs', cookies: 'not-a-cookie' })

  await input.fill('')
  await expect(importButton).toBeDisabled()
  expect(parserLoads).toBe(loadsAfterSuccess)
  expect(pageErrors).toEqual([])
})
