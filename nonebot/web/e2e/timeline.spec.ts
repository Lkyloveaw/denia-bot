import { expect, test, type Page, type Route } from '@playwright/test'
import { mockApi } from './support/mock-api'

type TimelineHandler = (route: Route, url: URL) => Promise<boolean>

type TimelineEntry = {
  id: string
  source: 'bilibili' | 'game_event'
  kind: string
  raw_id: string
  account_id: string
  account_name: string
  account_url: string | null
  title: string
  excerpt: string
  url: string | null
  published_at: string | number | null
  starts_at: string | number | null
  ends_at: string | number | null
  sort_at: string | number | null
  sessions: string[]
  delivery_status: string
  official: boolean
  game_id: string | null
}

const EMPTY_PAGE = {
  items: [],
  next_cursor: null,
  has_more: false,
  generated_at: '2026-12-14T00:00:00Z',
  errors: [],
}

function bilibiliItem(overrides: Partial<TimelineEntry> = {}): TimelineEntry {
  return {
    id: 'bili-1',
    source: 'bilibili',
    kind: 'dynamic',
    raw_id: '1001',
    account_id: '1',
    account_name: '测试 UP 主',
    account_url: 'https://space.bilibili.com/1',
    title: 'B 站动态一',
    excerpt: 'B 站动态摘要',
    url: 'https://www.bilibili.com/opus/1',
    published_at: '2026-12-12T10:00:00+08:00',
    starts_at: null,
    ends_at: null,
    sort_at: '2026-12-12T10:00:00+08:00',
    sessions: ['10001:group:123456'],
    delivery_status: 'sent',
    official: false,
    game_id: null,
    ...overrides,
  }
}

function gameItem(overrides: Partial<TimelineEntry> = {}): TimelineEntry {
  return {
    id: 'game-1',
    source: 'game_event',
    kind: 'activity',
    raw_id: 'evt-1',
    account_id: '2',
    account_name: '官方游戏号',
    account_url: 'https://example.com/game-account',
    title: '游戏活动一',
    excerpt: '游戏活动摘要',
    url: null,
    published_at: null,
    starts_at: '2026-12-05T10:00:00+08:00',
    ends_at: '2026-12-20T23:59:00+08:00',
    sort_at: '2026-12-05T10:00:00+08:00',
    sessions: ['10001:group:123456', '10001:private:10001'],
    delivery_status: 'pending',
    official: true,
    game_id: 'demo-game',
    ...overrides,
  }
}

async function mockTimeline(page: Page, handler: TimelineHandler): Promise<URL[]> {
  const requests: URL[] = []
  await mockApi(page)
  await page.route(/\/api\/timeline(?:\?|$)/, async (route) => {
    const url = new URL(route.request().url())
    requests.push(url)
    if (await handler(route, url)) return
    await route.fulfill({ json: EMPTY_PAGE })
  })
  return requests
}

test('renders items, applies filters, and paginates without duplicates', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  const firstPage = [
    bilibiliItem(),
    gameItem(),
    bilibiliItem({
      id: 'bili-bad',
      title: '危险链接条目',
      url: 'javascript:alert(1)',
      account_url: 'javascript:alert(2)',
      published_at: '2026-12-11T09:30:00+08:00',
      sort_at: '2026-12-11T09:30:00+08:00',
      delivery_status: 'failed',
      sessions: [],
    }),
  ]
  const secondPageItem = gameItem({
    id: 'game-2',
    title: '游戏活动二',
    raw_id: 'evt-2',
    url: 'https://example.com/game-event/evt-2',
    starts_at: '2026-12-01T10:00:00+08:00',
    ends_at: '2026-12-02T23:59:00+08:00',
    sort_at: '2026-12-01T10:00:00+08:00',
    delivery_status: 'skipped',
    official: false,
  })

  const requests = await mockTimeline(page, async (route, url) => {
    if (url.searchParams.get('cursor') === 'cursor-2') {
      await route.fulfill({
        json: {
          items: [firstPage[0], secondPageItem],
          next_cursor: null,
          has_more: false,
          generated_at: '2026-12-14T00:00:00Z',
          errors: [],
        },
      })
      return true
    }
    await route.fulfill({
      json: {
        items: firstPage,
        next_cursor: 'cursor-2',
        has_more: true,
        generated_at: '2026-12-14T00:00:00Z',
        errors: [],
      },
    })
    return true
  })

  await page.goto('/#/timeline')
  await expect(page.locator('h1')).toHaveCount(1)
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(3)

  const titles = page.locator('[data-test=timeline-item] [data-test=timeline-title]')
  await expect(titles.nth(0)).toContainText('B 站动态一')
  await expect(titles.nth(1)).toContainText('游戏活动一')
  await expect(titles.nth(2)).toContainText('危险链接条目')

  const bili = page.locator('[data-test=timeline-item]').nth(0)
  await expect(bili.locator('[data-test=timeline-source]')).toContainText('B 站动态')
  await expect(bili.locator('[data-test=timeline-official]')).toHaveCount(0)
  await expect(bili.locator('[data-test=timeline-time]')).toContainText('发布于')
  await expect(bili.locator('[data-test=timeline-time]')).toContainText('2026')
  await expect(bili.locator('[data-test=timeline-delivery]')).toContainText('已投递')
  await expect(bili.locator('[data-test=timeline-session]')).toHaveCount(1)
  await expect(bili.locator('[data-test=timeline-account-link]')).toHaveAttribute(
    'href',
    'https://space.bilibili.com/1',
  )
  await expect(bili.locator('[data-test=timeline-source-unavailable]')).toHaveCount(0)

  const article = bili.locator('[data-test=timeline-link]')
  await expect(article).toHaveAttribute('href', 'https://www.bilibili.com/opus/1')
  await expect(article).toHaveAttribute('target', '_blank')
  await expect(article).toHaveAttribute('rel', /noopener/)

  const event = page.locator('[data-test=timeline-item]').nth(1)
  await expect(event.locator('[data-test=timeline-source]')).toContainText('游戏活动')
  await expect(event.locator('[data-test=timeline-official]')).toHaveText('官方')
  await expect(event.locator('[data-test=timeline-time]')).toContainText('开始')
  await expect(event.locator('[data-test=timeline-time]')).toContainText('结束')
  await expect(event.locator('[data-test=timeline-time]')).not.toContainText('发布')
  await expect(event.locator('[data-test=timeline-session]')).toHaveCount(2)
  await expect(event.locator('[data-test=timeline-delivery]')).toContainText('待投递')
  await expect(event.locator('[data-test=timeline-account-link]')).toHaveAttribute(
    'href',
    'https://example.com/game-account',
  )
  await expect(event.locator('[data-test=timeline-source-unavailable]')).toHaveText(
    '原文不可用',
  )
  await expect(event.locator('[data-test=timeline-link]')).toHaveCount(0)

  const invalid = page.locator('[data-test=timeline-item]').nth(2)
  await expect(invalid.locator('[data-test=timeline-link]')).toHaveCount(0)
  await expect(invalid.locator('[data-test=timeline-account-link]')).toHaveCount(0)
  await expect(invalid.locator('[data-test=timeline-account]')).toContainText('测试 UP 主')
  await expect(invalid.locator('[data-test=timeline-source-unavailable]')).toBeVisible()
  await expect(invalid.locator('[data-test=timeline-delivery]')).toContainText('投递失败')

  await page.locator('[data-test=timeline-filter-account]').fill('测试账号')
  await page.locator('[data-test=timeline-filter-session]').fill('10001:group:123456')
  await page.locator('[data-test=timeline-filter-since]').fill('2026-12-01T00:00')
  await page.locator('[data-test=timeline-filter-until]').fill('2026-12-31T23:59')
  await page.locator('[data-test=timeline-filter-source] button').click()
  await page.getByRole('option', { name: 'B 站动态' }).click()

  const beforeFilter = requests.length
  await page.locator('[data-test=timeline-apply]').click()
  await expect.poll(() => requests.length).toBeGreaterThan(beforeFilter)
  await expect(page.locator('[data-test=timeline-apply]')).toBeEnabled()

  const filtered = requests[requests.length - 1]
  expect(filtered.searchParams.get('source')).toBe('bilibili')
  expect(filtered.searchParams.get('account')).toBe('测试账号')
  expect(filtered.searchParams.get('session')).toBe('10001:group:123456')
  expect(filtered.searchParams.get('since')).toBe('2026-12-01T00:00')
  expect(filtered.searchParams.get('until')).toBe('2026-12-31T23:59')
  expect(filtered.searchParams.get('cursor')).toBeNull()

  await expect(page.locator('[data-test=timeline-more]')).toBeVisible()
  const beforeMore = requests.length
  await page.locator('[data-test=timeline-more]').click()
  await expect.poll(() => requests.length).toBeGreaterThan(beforeMore)
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(4)

  const loadedEvent = page.locator('[data-test=timeline-item]').nth(3)
  await expect(loadedEvent.locator('[data-test=timeline-title]')).toContainText('游戏活动二')
  await expect(loadedEvent.locator('[data-test=timeline-account-link]')).toHaveAttribute(
    'href',
    'https://example.com/game-account',
  )
  await expect(loadedEvent.locator('[data-test=timeline-link]')).toHaveAttribute(
    'href',
    'https://example.com/game-event/evt-2',
  )
  await expect(loadedEvent.locator('[data-test=timeline-source-unavailable]')).toHaveCount(0)

  const more = requests[requests.length - 1]
  expect(more.searchParams.get('cursor')).toBe('cursor-2')
  expect(more.searchParams.get('source')).toBe('bilibili')
  expect(more.searchParams.get('account')).toBe('测试账号')
  expect(more.searchParams.get('session')).toBe('10001:group:123456')
  expect(more.searchParams.get('since')).toBe('2026-12-01T00:00')
  expect(more.searchParams.get('until')).toBe('2026-12-31T23:59')

  const loadedTitles = await titles.allTextContents()
  expect(new Set(loadedTitles).size).toBe(loadedTitles.length)

  const beforeReset = requests.length
  await page.locator('[data-test=timeline-reset]').click()
  await expect.poll(() => requests.length).toBeGreaterThan(beforeReset)
  await expect(page.locator('[data-test=timeline-filter-account]')).toHaveValue('')
  const reset = requests[requests.length - 1]
  expect(reset.searchParams.get('source')).toBeNull()
  expect(reset.searchParams.get('account')).toBeNull()
  expect(reset.searchParams.get('session')).toBeNull()
  expect(reset.searchParams.get('since')).toBeNull()
  expect(reset.searchParams.get('until')).toBeNull()

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  )
  expect(overflow).toBeLessThanOrEqual(0)
  expect(pageErrors).toEqual([])
})

test('shows the empty state when no timeline items exist', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await mockTimeline(page, async (route) => {
    await route.fulfill({ json: EMPTY_PAGE })
    return true
  })

  await page.goto('/#/timeline')
  await expect(page.locator('[data-test=timeline-empty]')).toBeVisible()
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(0)
  await expect(page.locator('[data-test=timeline-more]')).toHaveCount(0)
  await expect(page.locator('[data-test=timeline-error]')).toHaveCount(0)
  expect(pageErrors).toEqual([])
})

test('recovers from a failed load with retry', async ({ page }) => {
  let calls = 0
  await mockTimeline(page, async (route) => {
    calls += 1
    if (calls === 1) {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '后端暂不可用' }),
      })
      return true
    }
    await route.fulfill({
      json: {
        items: [bilibiliItem()],
        next_cursor: null,
        has_more: false,
        generated_at: '2026-12-14T00:00:00Z',
        errors: [],
      },
    })
    return true
  })

  await page.goto('/#/timeline')
  await expect(page.locator('[data-test=timeline-error]')).toBeVisible()
  await expect(page.locator('[data-test=timeline-error]')).toContainText('后端暂不可用')
  await expect(page.locator('[data-test=timeline-retry]')).toBeVisible()

  await page.locator('[data-test=timeline-retry]').click()
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(1)
  await expect(page.locator('[data-test=timeline-error]')).toHaveCount(0)
})

test('keeps available items and retries when one source degrades', async ({ page }) => {
  let calls = 0
  await mockTimeline(page, async (route) => {
    calls += 1
    if (calls === 1) {
      await route.fulfill({
        json: {
          items: [gameItem()],
          next_cursor: null,
          has_more: false,
          generated_at: '2026-12-14T00:00:00Z',
          errors: [{ source: 'game_event', reason: '游戏活动接口超时' }],
        },
      })
      return true
    }
    await route.fulfill({
      json: {
        items: [gameItem()],
        next_cursor: null,
        has_more: false,
        generated_at: '2026-12-14T00:00:00Z',
        errors: [],
      },
    })
    return true
  })

  await page.goto('/#/timeline')
  await expect(page.locator('[data-test=timeline-degraded]')).toBeVisible()
  await expect(page.locator('[data-test=timeline-degraded]')).toContainText('游戏活动接口超时')
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(1)

  await page.locator('[data-test=timeline-degraded] [data-test=timeline-retry]').click()
  await expect(page.locator('[data-test=timeline-degraded]')).toHaveCount(0)
  await expect(page.locator('[data-test=timeline-item]')).toHaveCount(1)
})
