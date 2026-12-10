import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Listbox from '../../src/components/ui/Listbox.vue'

describe('Listbox', () => {
  const options = [
    { value: 'a', label: 'A' },
    { value: 'b', label: 'B' },
    { value: 'c', label: 'C' },
  ]

  it('opens with ArrowDown and selects with Enter', async () => {
    const wrapper = mount(Listbox, { props: { modelValue: 'a', label: '模型', options } })
    const button = wrapper.get('button')
    await button.trigger('keydown', { key: 'ArrowDown' })
    expect(button.attributes('aria-expanded')).toBe('true')
    await button.trigger('keydown', { key: 'ArrowDown' })
    await button.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['b'])
  })

  it('closes on Escape', async () => {
    const wrapper = mount(Listbox, { props: { modelValue: 'a', label: '模型', options } })
    const button = wrapper.get('button')
    await button.trigger('keydown', { key: 'ArrowDown' })
    await button.trigger('keydown', { key: 'Escape' })
    expect(button.attributes('aria-expanded')).toBe('false')
  })
})
