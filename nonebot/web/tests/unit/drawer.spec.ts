import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import Drawer from '../../src/components/ui/Drawer.vue'

describe('Drawer', () => {
  let wrapper: { unmount: () => void } | null = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('renders no overlay or dialog while closed', () => {
    wrapper = mount(Drawer, {
      attachTo: document.body,
      props: { open: false, title: '详情' },
    })

    expect(document.querySelector('.overlay')).toBeNull()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it('teleports a right-side modal dialog with its title when open', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
    })
    wrapper = view
    await nextTick()

    const dialog = document.querySelector<HTMLElement>('[role="dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog?.parentElement).toBe(document.body)
    expect(dialog?.getAttribute('aria-modal')).toBe('true')
    expect(dialog?.querySelector('h2')?.textContent).toBe('详情')
    expect(dialog?.classList.contains('right')).toBe(true)
  })

  it('applies the left class when side is left', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情', side: 'left' },
    })
    wrapper = view
    await nextTick()

    const dialog = document.querySelector<HTMLElement>('[role="dialog"]')
    expect(dialog?.classList.contains('left')).toBe(true)
    expect(dialog?.classList.contains('right')).toBe(false)
  })

  it('emits close when Escape is pressed', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
    })
    wrapper = view
    await nextTick()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))

    expect(view.emitted('close')).toHaveLength(1)
  })

  it('emits close when the overlay is clicked', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
    })
    wrapper = view
    await nextTick()

    const overlay = document.querySelector<HTMLElement>('.overlay')
    expect(overlay).not.toBeNull()
    overlay!.click()

    expect(view.emitted('close')).toHaveLength(1)
  })

  it('does not emit close when clicking inside the drawer', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
      slots: { default: '<button>确定</button>' },
    })
    wrapper = view
    await nextTick()

    const action = document.querySelector<HTMLElement>('[role="dialog"] button')
    expect(action).not.toBeNull()
    action!.click()

    expect(view.emitted('close')).toBeUndefined()
  })

  it('focuses the first focusable element and restores focus to the trigger on close', async () => {
    const trigger = document.createElement('button')
    trigger.textContent = '打开详情'
    document.body.appendChild(trigger)
    trigger.focus()
    expect(document.activeElement).toBe(trigger)

    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
      slots: { default: '<button>操作</button>' },
    })
    wrapper = view

    // jsdom reports offsetParent as null for everything, which the trap filters out.
    const action = document.querySelector<HTMLElement>('[role="dialog"] button')!
    Object.defineProperty(action, 'offsetParent', { configurable: true, value: document.body })

    await nextTick()
    expect(document.activeElement).toBe(action)

    await view.setProps({ open: false })
    await nextTick()
    expect(document.activeElement).toBe(trigger)
  })

  it('locks body scroll while open and restores it on close', async () => {
    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: false, title: '详情' },
      slots: { default: '<button>操作</button>' },
    })
    wrapper = view

    await view.setProps({ open: true })
    await nextTick()
    expect(document.body.style.overflow).toBe('hidden')

    await view.setProps({ open: false })
    await nextTick()
    expect(document.body.style.overflow).toBe('')
  })

  it('removes its document keydown listener on unmount', async () => {
    const addEventListener = vi.spyOn(document, 'addEventListener')
    const removeEventListener = vi.spyOn(document, 'removeEventListener')

    const view = mount(Drawer, {
      attachTo: document.body,
      props: { open: true, title: '详情' },
    })
    wrapper = view
    await nextTick()

    const keydownAdds = addEventListener.mock.calls.filter(([type]) => type === 'keydown')
    expect(keydownAdds).toHaveLength(1)
    const handler = keydownAdds[0][1]

    view.unmount()
    wrapper = null

    expect(removeEventListener).toHaveBeenCalledWith('keydown', handler)
  })
})
