import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import ContextMenu from '../../src/components/ui/ContextMenu.vue'

type MenuItem = { id: string; label: string; disabled?: boolean }

const baseItems: MenuItem[] = [
  { id: 'copy', label: '复制' },
  { id: 'rename', label: '重命名' },
  { id: 'delete', label: '删除' },
]

const wrappers: Array<{ unmount: () => void }> = []

function mountMenu(items: MenuItem[] = baseItems) {
  const wrapper = mount(ContextMenu, {
    props: { items },
    slots: { default: '<button type="button">右键区域</button>' },
    attachTo: document.body,
  })
  wrappers.push(wrapper)
  return wrapper
}

function getMenu(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[role="menu"]')
}

function getMenuItems(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="menuitem"]'))
}

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.querySelectorAll('[role="menu"]').forEach((menu) => menu.remove())
})

describe('ContextMenu', () => {
  it('opens a teleported menu on contextmenu with one menuitem per item', async () => {
    const wrapper = mountMenu()
    expect(getMenu()).toBeNull()

    await wrapper.get('.context-menu-anchor').trigger('contextmenu', { clientX: 120, clientY: 80 })

    const menu = getMenu()
    expect(menu).not.toBeNull()
    expect(menu?.parentElement).toBe(document.body)
    expect(getMenuItems()).toHaveLength(baseItems.length)
    expect(getMenuItems().map((item) => item.textContent?.trim())).toEqual(['复制', '重命名', '删除'])
  })

  it('moves the active item with ArrowDown and selects it with Enter', async () => {
    const wrapper = mountMenu()
    const anchor = wrapper.get('.context-menu-anchor')
    await anchor.trigger('contextmenu', { clientX: 40, clientY: 40 })

    expect(getMenuItems().map((item) => item.classList.contains('active'))).toEqual([true, false, false])

    await anchor.trigger('keydown', { key: 'ArrowDown' })
    expect(getMenuItems().map((item) => item.classList.contains('active'))).toEqual([false, true, false])

    await anchor.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('select')).toEqual([['rename']])
    expect(getMenu()).toBeNull()
  })

  it('never selects disabled items', async () => {
    const wrapper = mountMenu([
      { id: 'locked', label: '锁定', disabled: true },
      { id: 'unlock', label: '解锁' },
    ])
    const anchor = wrapper.get('.context-menu-anchor')
    await anchor.trigger('contextmenu', { clientX: 40, clientY: 40 })

    await anchor.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('select')).toBeUndefined()
    expect(getMenu()).not.toBeNull()

    await anchor.trigger('keydown', { key: 'ArrowDown' })
    await anchor.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('select')).toEqual([['unlock']])
  })

  it('closes with Escape', async () => {
    const wrapper = mountMenu()
    const anchor = wrapper.get('.context-menu-anchor')
    await anchor.trigger('contextmenu', { clientX: 40, clientY: 40 })
    expect(getMenu()).not.toBeNull()

    await anchor.trigger('keydown', { key: 'Escape' })
    expect(getMenu()).toBeNull()
  })

  it('returns focus to the trigger when Escape closes the menu', async () => {
    const wrapper = mountMenu()
    const trigger = wrapper.get('button')
    ;(trigger.element as HTMLElement).focus()
    await trigger.trigger('keydown', { key: 'F10', shiftKey: true })
    expect(getMenu()).not.toBeNull()

    await trigger.trigger('keydown', { key: 'Escape' })
    expect(getMenu()).toBeNull()
    expect(document.activeElement).toBe(trigger.element)
  })

  it('opens with Shift+F10', async () => {
    const wrapper = mountMenu()
    expect(getMenu()).toBeNull()

    await wrapper.get('.context-menu-anchor').trigger('keydown', { key: 'F10', shiftKey: true })

    expect(getMenu()).not.toBeNull()
    expect(getMenuItems()).toHaveLength(baseItems.length)
  })

  it('closes on a pointerdown outside the menu', async () => {
    const wrapper = mountMenu()
    const anchor = wrapper.get('.context-menu-anchor')
    await anchor.trigger('contextmenu', { clientX: 40, clientY: 40 })
    expect(getMenu()).not.toBeNull()

    document.body.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
    await nextTick()

    expect(getMenu()).toBeNull()
  })
})
