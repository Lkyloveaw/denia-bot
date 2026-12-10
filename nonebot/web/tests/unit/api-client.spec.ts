import { describe, expect, it, vi, beforeEach } from 'vitest'
import { api, setCsrfProvider, setUnauthorizedHandler } from '../../src/api/client'

describe('api client', () => {
  beforeEach(() => {
    setCsrfProvider(() => 'csrf-token')
  })

  it('adds CSRF header on POST and surfaces detail', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ detail: '群号无效' }), { status: 400 }))
    await expect(
      api('/api/topic', { method: 'POST', body: { group: 'x' } }, fetchMock),
    ).rejects.toMatchObject({ status: 400, message: '群号无效' })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topic',
      expect.objectContaining({
        method: 'POST',
        credentials: 'same-origin',
        headers: expect.objectContaining({ 'X-CSRF-Token': 'csrf-token' }),
      }),
    )
  })

  it('does not add CSRF on GET', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }))
    await api('/api/state', {}, fetchMock)
    const headers = fetchMock.mock.calls[0][1].headers
    expect(headers).not.toHaveProperty('X-CSRF-Token')
  })

  it('calls the unauthorized handler on 401', async () => {
    const onUnauthorized = vi.fn()
    setUnauthorizedHandler(onUnauthorized)
    const fetchMock = vi.fn().mockResolvedValue(new Response('', { status: 401 }))
    await expect(api('/api/state', {}, fetchMock)).rejects.toMatchObject({ status: 401 })
    expect(onUnauthorized).toHaveBeenCalled()
  })
})
