import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import ToastHost from '../../src/components/ui/ToastHost.vue'
import { useToast } from '../../src/composables/useToast'

const toast = useToast()

function clearToasts() {
  for (const item of [...toast.items]) toast.dismiss(item.id)
}

beforeEach(() => {
  vi.useFakeTimers()
  clearToasts()
})

afterEach(() => {
  clearToasts()
  vi.useRealTimers()
})

describe('Toast', () => {
  it('keeps at most three visible messages', () => {
    toast.push('一')
    toast.push('二')
    toast.push('三')
    toast.push('四')

    expect(toast.items.map((item) => item.message)).toEqual(['二', '三', '四'])
  })

  it('deduplicates identical text', () => {
    toast.push('保存失败', 'error')
    toast.push('保存失败', 'info')

    expect(toast.items).toHaveLength(1)
    expect(toast.items[0].tone).toBe('error')
  })

  it('removes a message after about four seconds', () => {
    toast.push('已保存', 'success')

    vi.advanceTimersByTime(3999)
    expect(toast.items).toHaveLength(1)

    vi.advanceTimersByTime(1)
    expect(toast.items).toHaveLength(0)
  })

  it('renders role=status for informational messages and role=alert for errors', async () => {
    const host = mount(ToastHost)
    toast.push('已保存', 'success')
    toast.push('保存失败', 'error')
    await nextTick()

    expect(host.get('[role="status"]').text()).toBe('已保存')
    expect(host.get('[role="alert"]').text()).toBe('保存失败')
    host.unmount()
  })
})
