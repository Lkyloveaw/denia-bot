import { expect, test } from '@playwright/test'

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

test('meme page batch-edits weight and emotion without page errors', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  let categories = structuredClone(baseCategories)
  let batchBody: unknown = null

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
      return route.fulfill({ json: { categories, rules: { enabled: true, disabled_scopes: [] } } })
    }
    if (path === '/api/memes/metadata/batch' && request.method() === 'POST') {
      batchBody = request.postDataJSON()
      const body = batchBody as { items: Array<{ id: string; tags?: string; weight?: number }> }
      for (const item of body.items) {
        for (const category of categories) {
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
    if (path === '/api/memes/image/bbbbbbbbbbbb' || path === '/api/memes/image/cccccccccccc') {
      return route.fulfill({ contentType: 'image/png', body: Buffer.from('') })
    }
    return route.fulfill({ json: {} })
  })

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
  expect(batchBody).toEqual({
    items: [
      { id: 'bbbbbbbbbbbb', tags: '情绪:开心', weight: 2.5 },
      { id: 'cccccccccccc', tags: '情绪:开心', weight: 2.5 },
    ],
  })
  await expect(page.locator('[data-test=meme-card]').first().locator('.weight')).toHaveText('×2.50')
  expect(pageErrors).toEqual([])
})
