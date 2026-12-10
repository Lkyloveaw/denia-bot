import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { API_KEY } from '../../src/api/useApi'
import GeneratePage from '../../src/pages/tools/GeneratePage.vue'

describe('GeneratePage', () => {
  it('disables generation when provider is not configured', async () => {
    const api = {
      get: vi.fn().mockResolvedValue({ features: { image_gen: false, tts: false } }),
      post: vi.fn(),
    }
    const wrapper = mount(GeneratePage, { global: { provide: { [API_KEY as symbol]: api } } })
    await flushPromises()
    expect(wrapper.get('button[data-test=generate-image]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('后端模型未装配')
  })
})
