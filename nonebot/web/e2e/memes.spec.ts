import { expect, test, type Page } from '@playwright/test'

type Image = { id: string; mime: string; tags: string; weight: number; source: string }
type Category = { id: string; name: string; description: string; images: Image[] }

const baseCategories: Category[] = [
  {
    id: 'aaaaaaaaaaaa',
    name: '开心',
    description: '庆祝好消息',
    images: [
      { id: 'bbbbbbbbbbbb', mime: 'image/png', tags: '情绪:开心', weight: 1, source: '' },
      { id: 'cccccccccccc', mime: 'image/png', tags: '角色:守岸人', weight: 1.2, source: '' },
    ],
  },
  {
    id: 'dddddddddddd',
    name: '无语',
    description: '不知道说什么',
    images: [{ id: 'eeeeeeeeeeee', mime: 'image/png', tags: '', weight: 0.8, source: '' }],
  },
]

type MemeApi = {
  categories: Category[]
  batchBodies: unknown[]
  importBodies: unknown[]
  autoTagBodies: unknown[]
}

type MemeMockOptions = {
  failImport?: boolean
  failAutoTag?: boolean
}

async function mockMemeApi(page: Page, options: MemeMockOptions = {}): Promise<MemeApi> {
  const state: MemeApi = {
    categories: structuredClone(baseCategories),
    batchBodies: [],
    importBodies: [],
    autoTagBodies: [],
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
    if (path === '/api/memes' && request.method() === 'GET') {
      return route.fulfill({
        json: { categories: state.categories, rules: { enabled: true, disabled_scopes: [] } },
      })
    }
    if (path === '/api/memes/metadata/batch' && request.method() === 'POST') {
      const body = request.postDataJSON() as {
        items: Array<{ id: string; tags?: string; weight?: number }>
      }
      state.batchBodies.push(body)
      for (const item of body.items) {
        for (const category of state.categories) {
          category.images = category.images.map((image) =>
            image.id === item.id
              ? { ...image, tags: item.tags ?? image.tags, weight: item.weight ?? image.weight }
              : image,
          )
        }
      }
      const updated = body.items.map((item) => ({
        id: item.id,
        tags: item.tags ?? '',
        weight: item.weight ?? 1,
        source: '',
      }))
      return route.fulfill({ json: { images: updated } })
    }
    if (path === '/api/memes/import' && request.method() === 'POST') {
      state.importBodies.push(request.postDataJSON())
      if (options.failImport) {
        return route.fulfill({ status: 500, json: { detail: '本机表情包目录不存在' } })
      }
      return route.fulfill({
        json: {
          imported: 2,
          skipped: 1,
          failed: 1,
          categories: 1,
          errors: ['坏图.png: 无法识别图片'],
          more: false,
        },
      })
    }
    if (path === '/api/memes/auto-tag' && request.method() === 'POST') {
      const body = request.postDataJSON() as { category?: string }
      state.autoTagBodies.push(body)
      if (options.failAutoTag) {
        return route.fulfill({ status: 500, json: { detail: '自动标注服务不可用' } })
      }
      return route.fulfill({
        json: body.category ? { updated: 1, categories: 1 } : { updated: 3, categories: 2 },
      })
    }
    if (path.startsWith('/api/memes/image/') && request.method() === 'GET') {
      return route.fulfill({ contentType: 'image/png', body: Buffer.from('') })
    }
    return route.fulfill({ json: {} })
  })
  return state
}

test('meme page batch-edits weight and emotion without page errors', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockMemeApi(page)

  await page.goto('/#/memes')
  await expect(page.locator('h1')).toHaveText('表情包')
  await expect(page.locator('[data-test=memes-page]')).toBeVisible()
  await expect(page.locator('.set-row')).toHaveCount(2)

  await page.locator('.select-all input').check()
  await expect(page.getByText('已选 2 张')).toBeVisible()
  await page.getByRole('button', { name: '开心', exact: true }).click()
  await page.locator('input[aria-label="批量权重"]').fill('2.5')
  await page.getByRole('button', { name: '应用到所选' }).click()

  await expect(page.getByText('已更新 2 张图片')).toBeVisible()
  expect(state.batchBodies).toEqual([
    {
      items: [
        { id: 'bbbbbbbbbbbb', tags: '情绪:开心', weight: 2.5 },
        { id: 'cccccccccccc', tags: '情绪:开心', weight: 2.5 },
      ],
    },
  ])
  await expect(page.locator('[data-test=meme-card]').first().locator('.weight')).toHaveText('×2.50')
  expect(pageErrors).toEqual([])
})

test('meme page imports the sticker tree and auto-tags all or one category', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockMemeApi(page)

  await page.goto('/#/memes')
  await expect(page.locator('.set-row')).toHaveCount(2)

  await page.locator('[data-test="meme-import"]').click()
  await expect(page.locator('[data-test="meme-import-receipt"]')).toHaveText(
    '导入 2 张；跳过重复 1 张；新建 1 个分类；失败 1 条',
  )
  await expect(page.locator('[data-test="meme-import-errors"]')).toContainText('坏图.png')
  expect(state.importBodies).toEqual([{}])

  await page.locator('[data-test="meme-auto-tag"]').click()
  await expect(page.locator('[data-test="meme-auto-tag-receipt"]')).toHaveText(
    '已重新标注 3 张，覆盖 2 个分类',
  )
  expect(state.autoTagBodies).toEqual([{}])

  await page.locator('[data-test="meme-auto-tag-category"]').click()
  await expect(page.locator('[data-test="meme-auto-tag-receipt"]')).toHaveText(
    '已重新标注 1 张，覆盖 1 个分类（开心）',
  )
  expect(state.autoTagBodies).toEqual([{}, { category: 'aaaaaaaaaaaa' }])

  await expect(page.locator('select')).toHaveCount(0)
  expect(pageErrors).toEqual([])
})

test('meme page reports import and auto-tag errors inline', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const state = await mockMemeApi(page, { failImport: true, failAutoTag: true })

  await page.goto('/#/memes')
  await expect(page.locator('.set-row')).toHaveCount(2)

  await page.locator('[data-test="meme-import"]').click()
  await expect(page.locator('[data-test="meme-import-error"]')).toContainText(
    '本机表情包目录不存在',
  )
  expect(state.importBodies).toEqual([{}])

  await page.locator('[data-test="meme-auto-tag"]').click()
  await expect(page.locator('[data-test="meme-auto-tag-error"]')).toContainText(
    '自动标注服务不可用',
  )
  expect(state.autoTagBodies).toEqual([{}])
  expect(pageErrors).toEqual([])
})
