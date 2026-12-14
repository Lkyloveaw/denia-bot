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

export async function mockApi(page: Page): Promise<void> {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    if (path === '/api/session') {
      return route.fulfill({ json: { csrf: 'csrf-token', must_change: false } })
    }
    if (path === '/api/meta') return route.fulfill({ json: meta })
    if (path === '/api/overview') return route.fulfill({ json: overview })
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
    return route.fulfill({ json: {} })
  })
  await page.route('**/legacy*', async (route) => {
    return route.fulfill({
      contentType: 'text/html',
      body: '<!doctype html><html><body><div class="legacy-banner">旧版页面</div><main>legacy</main></body></html>',
    })
  })
}
