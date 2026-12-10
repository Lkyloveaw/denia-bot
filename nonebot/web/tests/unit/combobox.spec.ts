import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Combobox from '../../src/components/ui/Combobox.vue'

describe('Combobox', () => {
  const options = [
    { value: 'a', label: 'Alpha' },
    { value: 'b', label: 'Bravo' },
    { value: 'c', label: 'Charlie' },
  ]

  it('opens on focus and filters case-insensitively while emitting the raw query', async () => {
    const wrapper = mount(Combobox, { props: { modelValue: '', label: '模型', options } })
    const input = wrapper.get('[role=combobox]')

    await input.trigger('focus')
    expect(input.attributes('aria-expanded')).toBe('true')
    expect(wrapper.findAll('[role=option]')).toHaveLength(3)

    await input.setValue('B')
    const filtered = wrapper.findAll('[role=option]')
    expect(filtered).toHaveLength(1)
    expect(filtered[0].text()).toBe('Bravo')
    expect(wrapper.emitted('search')).toEqual([['B']])
    expect(wrapper.emitted('update:modelValue')).toEqual([['']])
  })

  it('selects the filtered option with ArrowDown then Enter and closes', async () => {
    const wrapper = mount(Combobox, { props: { modelValue: '', label: '模型', options } })
    const input = wrapper.get('[role=combobox]')

    await input.trigger('focus')
    await input.setValue('r')
    expect(wrapper.findAll('[role=option]')).toHaveLength(2)

    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([[''], ['c']])
    expect(input.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[role=listbox]').exists()).toBe(false)
  })

  it('closes the popup on Escape', async () => {
    const wrapper = mount(Combobox, { props: { modelValue: '', label: '模型', options } })
    const input = wrapper.get('[role=combobox]')

    await input.trigger('focus')
    expect(wrapper.find('[role=listbox]').exists()).toBe(true)

    await input.trigger('keydown', { key: 'Escape' })
    expect(input.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[role=listbox]').exists()).toBe(false)
  })

  it('commits the trimmed query as a custom value when allowCustom is enabled', async () => {
    const wrapper = mount(Combobox, {
      props: { modelValue: '', label: '模型', options, allowCustom: true },
    })
    const input = wrapper.get('[role=combobox]')

    await input.setValue('  custom  ')
    expect(input.attributes('aria-expanded')).toBe('true')
    expect(wrapper.findAll('[role=option]')).toHaveLength(0)

    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['custom']])
    expect(input.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[role=listbox]').exists()).toBe(false)
  })

  it('disables the input when disabled', () => {
    const wrapper = mount(Combobox, {
      props: { modelValue: '', label: '模型', options, disabled: true },
    })
    const input = wrapper.get('[role=combobox]').element as HTMLInputElement

    expect(input.disabled).toBe(true)
  })
})
