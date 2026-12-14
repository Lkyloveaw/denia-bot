import type { Page } from '@playwright/test'

const overview = {
  generated_at: 1760000000,
  cache_ttl: 5,
  bot: { ok: true, connected: true, pid: 1, uptime: 3600, version: 'test', started_at: 0 },
  today: {
    ok: true,
    messages: 12,
    replies: 10,
    tokens: 1234,
    tasks_pending: 3,
    tasks_running: 1,
    subscriptions_due: 2,
    alerts: 1,
  },
  recent: [{ at: 1, kind: 'status', title: 'CPU 告警', detail: '90%', href: '#/status' }],
  server: {
    ok: true,
    enabled: true,
    cpu: 12.3,
    memory: 55,
    disk: 61,
    load: '0.4 / 8 核',
    uptime: 3600,
    temp: null,
    llm: { ok: 8, total: 10, fail: 2, p95_ms: 1200, avg_ms: 800 },
    rate: {
      total_per_min: 9.0,
      recv_per_min: 6.0,
      sent_per_min: 3.0,
      window_seconds: 60,
      samples: 2,
    },
  },
  errors: [],
}

const meta = {
  version: 'test',
  package_version: 'test',
  build: { commit: 'test', built_at: '2026-12-10T00:00:00Z' },
  features: { assistant: false, files: false, image_gen: false, tts: false },
}

const topicGroups = [
  { group_id: '10001', enabled: true },
  { group_id: '10002', enabled: false },
]

const presetConfig = {
  mode: 'light',
  skin: 'scandi',
  style: 'large',
  background: { kind: 'preset', preset: 'forest', value: '', scope: 'full' },
  misc: { radius: 6, sidebarLayout: 'line', iconColor: 'black' },
}

const presets = {
  presets: [{ name: '测试预设', builtin: false, config: presetConfig }],
  names: ['测试预设'],
  count: 1,
  max: 50,
  invalid: [],
}

export const pluginSwitchCatalog = {
  onboarded: true,
  disabled: [] as string[],
  plugins: [
    {
      id: 'gate',
      module: 'plugins.gate',
      label: '消息入口与触发规则',
      description: '群聊 @、回复和指令路由；关闭后聊天入口不完整。',
      core: true,
      guide: false,
      enabled: true,
    },
    {
      id: 'meme',
      module: 'plugins.meme',
      label: '表情包',
      description: '表情包分类、上传和按场景发送。',
      core: false,
      guide: true,
      enabled: true,
    },
    {
      id: 'bilibili',
      module: 'plugins.bilibili',
      label: 'B站动态订阅',
      description: '按会话订阅 UP 主动态并推送卡片。',
      core: false,
      guide: true,
      enabled: true,
    },
    {
      id: 'meme_learn',
      module: 'plugins.meme_learn',
      label: '表情包学习',
      description: '视觉模型识别并入库新表情；依赖表情包插件。',
      core: false,
      guide: false,
      enabled: true,
    },
  ],
  path: 'data/plugins.json',
}

export const pluginSchemaCatalog = {
  available: true,
  reason: null,
  version: 'sha256:mock-version',
  plugins: [],
}

export const memesFixture = {
  categories: [],
  rules: { enabled: true, disabled_scopes: [] as string[] },
}

export const memeImportFixture = {
  imported: 0,
  skipped: 0,
  failed: 0,
  categories: 0,
  errors: [] as string[],
  more: false,
}

export const memeAutoTagFixture = { updated: 0, categories: 0 }

export async function mockApi(page: Page): Promise<void> {
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const method = request.method()
    const url = new URL(request.url())
    const path = url.pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') return route.fulfill({ json: meta })
    if (path === '/api/plugins' && method === 'GET') {
      return route.fulfill({ json: pluginSwitchCatalog })
    }
    if (path === '/api/plugins' && method === 'POST') {
      return route.fulfill({
        json: { ...pluginSwitchCatalog, changed: true, restart_required: false },
      })
    }
    if (path === '/api/plugins/schema' && method === 'GET') {
      return route.fulfill({ json: pluginSchemaCatalog })
    }
    if (path === '/api/memes' && method === 'GET') {
      return route.fulfill({ json: memesFixture })
    }
    if (path === '/api/memes/import' && method === 'POST') {
      return route.fulfill({ json: memeImportFixture })
    }
    if (path === '/api/memes/auto-tag' && method === 'POST') {
      return route.fulfill({ json: memeAutoTagFixture })
    }
    if (path === '/api/overview') return route.fulfill({ json: overview })
    if (path === '/api/timeline') {
      return route.fulfill({
        json: {
          items: [],
          next_cursor: null,
          has_more: false,
          generated_at: '2026-12-14T00:00:00Z',
          errors: [],
        },
      })
    }
    if (path === '/api/bot-name') {
      return route.fulfill({ json: { name: '达妮娅', source: 'default' } })
    }
    if (path === '/api/persona/current') {
      return route.fulfill({
        json: {
          templates: [{ name: '默认' }],
          content: '你是达妮娅。',
          active_model: 'test-model',
          resolved: { template: '默认', exists: true },
          current: { exists: true },
          publication: { published: true },
        },
      })
    }
    if (path === '/api/model-pref') {
      return route.fulfill({
        json: {
          provider: { base_url: 'http://127.0.0.1:8000/v1', key_configured: false },
          state: { primary_model: 'test-model', secondary_model: null },
          active_model: 'test-model',
          publication: { published: true },
        },
      })
    }
    if (path === '/api/master-aware') {
      return route.fulfill({ json: { owner_ids: [], title: null } })
    }
    if (path === '/api/superusers') {
      return route.fulfill({ json: { users: [], source: 'env', max: 50 } })
    }
    if (path === '/api/token') {
      return route.fulfill({
        json: {
          totals: { today: 1, week: 2, month: 3, all: 4 },
          models: [],
          daily: [],
          range: { days: 7 },
        },
      })
    }
    if (path === '/api/state') {
      return route.fulfill({
        json: {
          users: ['10001'],
          groups: topicGroups,
          weather: { host: '', configured: false },
          pushes: [],
          epic: {},
        },
      })
    }
    if (path.startsWith('/api/group/')) {
      const groupId = decodeURIComponent(path.slice('/api/group/'.length))
      if (groupId === '10002') {
        return route.fulfill({ json: { enabled: false, topics: [], speakers: [] } })
      }
      return route.fulfill({
        json: {
          enabled: true,
          topics: [
            ['咖啡', 5],
            ['旅行', 2],
            ['音乐', 1],
          ],
          speakers: [
            { user_id: '20001', display_name: '小明', count: 6 },
            { user_id: '20002', display_name: '', count: 2 },
          ],
        },
      })
    }
    if (path === '/api/password') return route.fulfill({ json: { ok: true } })
    if (path === '/api/theme/presets' && route.request().method() === 'GET') {
      return route.fulfill({ json: presets })
    }
    if (path === '/api/theme/presets') {
      return route.fulfill({ json: { name: '测试预设', builtin: false } })
    }
    if (path === '/api/theme/presets/apply') {
      return route.fulfill({ json: { name: '测试预设', builtin: false, config: presetConfig } })
    }
    if (path === '/api/theme/presets/delete') {
      return route.fulfill({ json: { name: '测试预设', builtin: false } })
    }
    if (path === '/api/appearance/background') {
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
  await page.route('**/legacy*', async (route) => {
    return route.fulfill({
      contentType: 'text/html',
      body: '<!doctype html><html><body><div class="legacy-banner">旧版页面</div><main>legacy</main></body></html>',
    })
  })
}