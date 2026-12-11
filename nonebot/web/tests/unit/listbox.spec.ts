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

  it('moves aria-activedescendant to the focused trigger', async () => {
    const wrapper = mount(Listbox, { props: { modelValue: 'a', label: '模型', options } })
    const button = wrapper.get('button')
    await button.trigger('keydown', { key: 'ArrowDown' })
    const popup = wrapper.get('[role=listbox]')
    const items = popup.findAll('[role=option]')
    expect(button.attributes('aria-activedescendant')).toBe(items[0].attributes('id'))
    expect(popup.attributes('aria-activedescendant')).toBeUndefined()
  })

  it('supports first-letter typeahead and skips disabled options', async () => {
    const withDisabled = [
      { value: 'alpha', label: 'Alpha' },
      { value: 'bravo', label: 'Bravo', disabled: true },
      { value: 'charlie', label: 'Charlie' },
    ]
    const wrapper = mount(Listbox, {
      props: { modelValue: 'alpha', label: '模型', options: withDisabled },
    })
    const button = wrapper.get('button')

    await button.trigger('keydown', { key: 'b' })
    expect(button.attributes('aria-expanded')).toBe('false')

    await button.trigger('keydown', { key: 'c' })
    expect(button.attributes('aria-expanded')).toBe('true')
    const active = wrapper.get('[role=option].active')
    expect(active.text()).toBe('Charlie')

    await button.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['charlie'])
  })
})
