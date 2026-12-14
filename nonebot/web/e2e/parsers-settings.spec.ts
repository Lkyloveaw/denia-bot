import { expect, test, type Page } from '@playwright/test'

const schema = {
  arbiter: {
    type: 'bool',
    description: '仲裁机制',
    hint: '开启后群内机器人通过表情协调，减少重复解析。',
    default: true,
  },
  debounce_interval: {
    type: 'int',
    description: '防抖秒数',
    hint: '设为 0 表示不启用防抖机制',
    slider: { min: 0, max: 600, step: 10 },
    default: 300,
  },
  whitelist: {
    type: 'list',
    description: '解析白名单',
    hint: '每行填写 group:群号 或 private:QQ号',
    default: [],
  },
  clean_cron: {
    type: 'string',
    description: '自动清理缓存的触发周期',
    hint: '分 时 日 月 周',
    default: '30 2 * * *',
  },
  require_at_in_group: {
    type: 'bool',
    description: '群组消息必须@机器人',
    default: true,
  },
  proxy: { type: 'string', description: '代理地址', default: '' },
  parsers_template: {
    type: 'template_list',
    templates: {
      bilibili: {
        name: 'B站解析器',
        items: {
          enable: { type: 'bool', description: '启用', default: true },
          use_proxy: { type: 'bool', description: '使用代理', default: false },
          cookies: { type: 'text', description: 'Cookies', hint: '选填', default: '' },
          video_quality: {
            type: 'string',
            description: 'B站视频分辨率',
            hint: '高画质可能需要登录',
            options: ['_720P', '_1080P'],
            labels: ['720P 高清', '1080P 全高清'],
            default: '_720P',
          },
          video_codec_list: {
            type: 'list',
            description: 'B站视频编码',
            hint: '按优先顺序回退',
            options: ['AVC', 'AV1', 'HEV'],
            default: ['AVC'],
          },
        },
      },
      xhs: {
        name: '小红书解析器',
        items: {
          enable: { type: 'bool', description: '启用', default: true },
          use_proxy: { type: 'bool', description: '使用代理', default: false },
          cookies: { type: 'text', description: 'Cookies', default: '' },
        },
      },
    },
  },
}

type Payload = {
  version: string
  general: Record<string, unknown>
  platforms: Record<string, Record<string, unknown>>
  baseline: Record<string, unknown>
  summary: Record<string, unknown>
  schema: Record<string, unknown>
  secrets: Record<string, boolean>
}

function payload(overrides: Partial<Payload> = {}): Payload {
  return {
    version: 'v1',
    general: {
      arbiter: true,
      debounce_interval: 300,
      whitelist: [],
      clean_cron: '30 2 * * *',
      require_at_in_group: true,
      proxy: '',
    },
    platforms: {
      bilibili: {
        enable: true,
        use_proxy: false,
        cookies: '',
        video_quality: '_720P',
        video_codec_list: ['AVC'],
      },
      xhs: { enable: false, use_proxy: false, cookies: '' },
    },
    baseline: {},
    summary: { total: 2, enabled: 1, names: ['bilibili'] },
    schema,
    secrets: { proxy: false, 'bilibili.cookies': true, 'xhs.cookies': false },
    ...overrides,
  }
}

async function mockShell(page: Page): Promise<void> {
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
      return route.fulfill({ json: { users: [], groups: [], weather: {}, pushes: [], epic: {} } })
    }
    return route.fulfill({ json: {} })
  })
  // Vite dev serves modules under /src/...; keep the mock globs from
  // swallowing them without a build.
  await page.route('**/src/**', (route) => route.continue())
}

test('parser settings renders schema types, secrets and read-only fields', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await mockShell(page)
  await page.route('**/api/parser', (route) => {
    const data = payload()
    // The backend blanks secrets; include raw values here to prove the page
    // never echoes them into the DOM.
    data.platforms.bilibili.cookies = 'super-secret-cookie'
    data.general.proxy = 'http://user:pass@proxy.invalid:7890'
    return route.fulfill({ json: data })
  })

  await page.goto('/#/parsers/settings')
  await expect(page.locator('h1')).toHaveText('解析器设置')
  await expect(page.locator('[data-test=parser-settings-page]')).toBeVisible()

  await expect(
    page.locator('[data-test=parser-field-general-arbiter] input[role=switch]'),
  ).toBeChecked()
  await expect(page.locator('[data-test=parser-int-general-debounce_interval]')).toHaveValue(
    '300',
  )
  await expect(page.locator('[data-test=parser-slider-general-debounce_interval]')).toHaveValue(
    '300',
  )
  await expect(page.locator('[data-test=parser-field-general-whitelist]')).toContainText(
    '尚未添加任何项',
  )
  await expect(page.locator('[data-test=parser-input-general-clean_cron]')).toHaveValue(
    '30 2 * * *',
  )
  await expect(
    page.locator('[data-test=parser-readonly-general-require_at_in_group]'),
  ).toBeDisabled()
  await expect(page.locator('[data-test=parser-readonly-general-require_at_in_group]')).toBeChecked()

  const proxyInput = page.locator('[data-test=parser-secret-input-general-proxy]')
  await expect(proxyInput).toHaveAttribute('type', 'password')
  await expect(proxyInput).toHaveValue('')
  await expect(page.locator('[data-test=parser-secret-status-general-proxy]')).toHaveText(
    '未配置',
  )

  await page.locator('[data-test=parser-settings-tab-bilibili]').click()
  await expect(page.locator('[data-test=parser-secret-status-bilibili-cookies]')).toHaveText(
    '已配置',
  )
  await expect(page.locator('[data-test=parser-secret-input-bilibili-cookies]')).toHaveValue('')
  await expect(page.locator('[data-test=parser-secret-input-bilibili-cookies]')).toHaveAttribute(
    'placeholder',
    '已配置；留空保持现有值',
  )
  await expect(page.locator('[data-test=parser-select-bilibili-video_quality]')).toContainText(
    '720P 高清',
  )
  await expect(page.locator('[data-test=parser-list-bilibili-video_codec_list]')).toContainText(
    'AVC',
  )
  await expect(
    page.locator('[data-test=parser-field-bilibili-enable] input[role=switch]'),
  ).toBeChecked()

  const exposed = await page
    .locator('input, textarea')
    .evaluateAll((nodes) =>
      nodes.map((node) => (node as HTMLInputElement).value).join('\n'),
    )
  expect(exposed).not.toContain('super-secret-cookie')
  expect(exposed).not.toContain('http://user:pass@proxy.invalid')

  await page.locator('[data-test=parser-settings-search]').fill('小红书')
  await expect(page.locator('[data-test=parser-settings-tab-bilibili]')).toHaveCount(0)
  await expect(page.locator('[data-test=parser-settings-tab-xhs]')).toBeVisible()
  await page.locator('[data-test=parser-settings-search]').fill('')
  await expect(page.locator('[data-test=parser-settings-tab-bilibili]')).toBeVisible()

  expect(pageErrors).toEqual([])
})

test('parser settings saves general and platform edits', async ({ page }) => {
  await mockShell(page)
  let posted: Record<string, unknown> | null = null
  let postedHeaders: Record<string, string> = {}
  await page.route('**/api/parser', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: payload() })
    posted = route.request().postDataJSON() as Record<string, unknown>
    postedHeaders = route.request().headers()
    const saved = payload()
    saved.version = 'v2'
    saved.general = {
      ...saved.general,
      arbiter: false,
      debounce_interval: 120,
      whitelist: ['private:10001'],
    }
    saved.platforms = {
      ...saved.platforms,
      bilibili: {
        ...saved.platforms.bilibili,
        video_quality: '_1080P',
        video_codec_list: ['AVC', 'AV1'],
      },
    }
    return route.fulfill({ json: saved })
  })

  await page.goto('/#/parsers/settings')
  await page.locator('[data-test=parser-field-general-arbiter] input[role=switch]').click()
  await page.locator('[data-test=parser-int-general-debounce_interval]').fill('120')
  await page.locator('[data-test=parser-list-input-general-whitelist]').fill('private:10001')
  await page.locator('[data-test=parser-list-input-general-whitelist]').press('Enter')
  await expect(page.locator('[data-test=parser-field-general-whitelist]')).toContainText(
    'private:10001',
  )

  await page.locator('[data-test=parser-settings-tab-bilibili]').click()
  await page.locator('[data-test=parser-select-bilibili-video_quality] button').click()
  await page.locator('.listbox-option').filter({ hasText: '1080P 全高清' }).click()
  await page
    .locator('[data-test=parser-list-bilibili-video_codec_list]')
    .getByRole('button', { name: '+ AV1' })
    .click()

  await expect(page.locator('[data-test=parser-settings-dirty]')).toContainText(
    '项未保存改动',
  )
  await page.locator('[data-test=parser-settings-save]').click()
  await expect(page.getByText('解析器设置已保存，重启机器人后生效')).toBeVisible()

  expect(posted).not.toBeNull()
  expect(postedHeaders['x-csrf-token']).toBe('csrf-token')
  const body = posted as unknown as Record<string, unknown>
  expect(body.version).toBe('v1')
  const general = body.general as Record<string, unknown>
  expect(general.arbiter).toBe(false)
  expect(general.debounce_interval).toBe(120)
  expect(general.whitelist).toEqual(['private:10001'])
  expect(general).not.toHaveProperty('require_at_in_group')
  expect(general).not.toHaveProperty('proxy')
  const platforms = body.platforms as Record<string, Record<string, unknown>>
  expect(platforms.bilibili.video_quality).toBe('_1080P')
  expect(platforms.bilibili.video_codec_list).toEqual(['AVC', 'AV1'])
  expect(platforms.bilibili).not.toHaveProperty('cookies')
  expect(Object.keys(platforms).sort()).toEqual(['bilibili', 'xhs'])
  expect(body.clear_secrets).toEqual([])
})

test('parser settings keeps blank secrets and clears configured secrets explicitly', async ({
  page,
}) => {
  await mockShell(page)
  let configured = true
  const posts: Record<string, unknown>[] = []
  let revision = 1
  await page.route('**/api/parser', (route) => {
    if (route.request().method() === 'GET') {
      return route.fulfill({
        json: payload({ secrets: { proxy: false, 'bilibili.cookies': configured } }),
      })
    }
    const body = route.request().postDataJSON() as Record<string, unknown>
    posts.push(body)
    const platforms = body.platforms as Record<string, Record<string, unknown>> | undefined
    const cleared = (body.clear_secrets as string[] | undefined) ?? []
    if (platforms?.bilibili?.cookies) configured = true
    if (cleared.includes('bilibili.cookies')) configured = false
    revision += 1
    return route.fulfill({
      json: payload({
        version: `v${revision}`,
        secrets: { proxy: false, 'bilibili.cookies': configured },
      }),
    })
  })

  await page.goto('/#/parsers/settings')
  await page.locator('[data-test=parser-settings-tab-bilibili]').click()
  await page
    .locator('[data-test=parser-secret-input-bilibili-cookies]')
    .fill('fresh-cookie-value')
  await page.locator('[data-test=parser-settings-save]').click()
  await expect.poll(() => posts.length).toBe(1)
  await expect(page.getByText('解析器设置已保存，重启机器人后生效')).toBeVisible()

  expect(posts).toHaveLength(1)
  const firstPlatforms = posts[0].platforms as Record<string, Record<string, unknown>>
  expect(firstPlatforms.bilibili.cookies).toBe('fresh-cookie-value')
  expect(posts[0].clear_secrets).toEqual([])
  await expect(page.locator('[data-test=parser-secret-input-bilibili-cookies]')).toHaveValue('')
  await expect(page.locator('[data-test=parser-secret-status-bilibili-cookies]')).toHaveText(
    '已配置',
  )

  await page
    .locator('[data-test=parser-secret-clear-bilibili-cookies] input[type=checkbox]')
    .check()
  await expect(page.locator('[data-test=parser-secret-status-bilibili-cookies]')).toHaveText(
    '保存后清除',
  )
  await page.locator('[data-test=parser-settings-save]').click()
  await expect.poll(() => posts.length).toBe(2)

  expect(posts).toHaveLength(2)
  const secondPlatforms = posts[1].platforms as Record<string, Record<string, unknown>>
  expect(secondPlatforms.bilibili).not.toHaveProperty('cookies')
  expect(posts[1].clear_secrets).toEqual(['bilibili.cookies'])
  await expect(page.locator('[data-test=parser-secret-status-bilibili-cookies]')).toHaveText(
    '未配置',
  )
})

test('parser settings reports a version conflict and reloads', async ({ page }) => {
  await mockShell(page)
  let gets = 0
  await page.route('**/api/parser', (route) => {
    if (route.request().method() === 'GET') {
      gets += 1
      return route.fulfill({ json: payload({ version: `v${gets}` }) })
    }
    return route.fulfill({
      status: 409,
      json: { detail: '配置已被其他操作修改，请重新加载后再保存' },
    })
  })

  await page.goto('/#/parsers/settings')
  await page.locator('[data-test=parser-field-general-arbiter] input[role=switch]').click()
  await page.locator('[data-test=parser-settings-save]').click()
  await expect(page.locator('[data-test=parser-settings-conflict]')).toContainText(
    '配置已被其他操作修改',
  )
  expect(gets).toBe(1)

  await page.locator('[data-test=parser-settings-reload]').click()
  await expect(page.locator('[data-test=parser-settings-conflict]')).toHaveCount(0)
  await expect.poll(() => gets).toBe(2)
})

test('parser settings bulk enables and disables platforms', async ({ page }) => {
  await mockShell(page)
  let posted: Record<string, unknown> | null = null
  await page.route('**/api/parser', (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: payload() })
    posted = route.request().postDataJSON() as Record<string, unknown>
    const saved = payload({ version: 'v2' })
    saved.platforms = {
      bilibili: { ...saved.platforms.bilibili, enable: false },
      xhs: { ...saved.platforms.xhs, enable: false },
    }
    return route.fulfill({ json: saved })
  })

  await page.goto('/#/parsers/settings')
  await page.locator('[data-test=parser-bulk-disable]').click()
  await expect(page.locator('[data-test=parser-bulk-status]')).toContainText('已把 1 个平台设为关闭')
  await page.locator('[data-test=parser-bulk-enable]').click()
  await expect(page.locator('[data-test=parser-bulk-status]')).toContainText('已把 2 个平台设为开启')
  await page.locator('[data-test=parser-bulk-disable]').click()
  await expect(page.locator('[data-test=parser-bulk-status]')).toContainText('已把 2 个平台设为关闭')

  await page.locator('[data-test=parser-settings-save]').click()
  await expect(page.getByText('解析器设置已保存，重启机器人后生效')).toBeVisible()
  expect(posted).not.toBeNull()
  const platforms = (posted as unknown as Record<string, unknown>).platforms as Record<
    string,
    Record<string, unknown>
  >
  expect(platforms.bilibili.enable).toBe(false)
  expect(platforms.xhs.enable).toBe(false)
})

test('parsers page links to the full settings editor', async ({ page }) => {
  await mockShell(page)
  await page.route('**/api/parser', (route) => route.fulfill({ json: payload() }))

  await page.goto('/#/parsers')
  const link = page.locator('[data-test=parser-settings-link]')
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '#/parsers/settings')
  await link.click()
  await expect(page).toHaveURL(/#\/parsers\/settings$/)
  await expect(page.locator('h1')).toHaveText('解析器设置')
  await expect(page.locator('[data-test=parser-settings-page]')).toBeVisible()
})
