import { nextTick, onBeforeUnmount, watch, type Ref } from 'vue'

const FOCUSABLE =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'

let lockCount = 0
let previousOverflow = ''

function lockBodyScroll(): void {
  if (lockCount === 0) {
    previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  lockCount += 1
}

function unlockBodyScroll(): void {
  if (lockCount === 0) return
  lockCount -= 1
  if (lockCount === 0) document.body.style.overflow = previousOverflow
}

export function useFocusTrap(
  container: Ref<HTMLElement | null>,
  active: Ref<boolean>,
  onEscape?: () => void,
) {
  let previous: HTMLElement | null = null
  let locked = false

  function lock() {
    if (locked) return
    locked = true
    lockBodyScroll()
  }

  function unlock() {
    if (!locked) return
    locked = false
    unlockBodyScroll()
  }

  function focusable(): HTMLElement[] {
    const root = container.value
    if (!root) return []
    return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
      (element) => !element.hasAttribute('disabled') && element.offsetParent !== null,
    )
  }

  function onKeydown(event: KeyboardEvent) {
    if (!active.value) return
    if (event.key === 'Escape') {
      event.preventDefault()
      onEscape?.()
      return
    }
    if (event.key !== 'Tab') return
    const items = focusable()
    if (items.length === 0) {
      event.preventDefault()
      container.value?.focus()
      return
    }
    const first = items[0]
    const last = items[items.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  watch(
    active,
    (open) => {
      if (open) {
        lock()
        previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
        void nextTick(() => {
          const items = focusable()
          ;(items[0] ?? container.value)?.focus()
          document.addEventListener('keydown', onKeydown)
        })
      } else {
        document.removeEventListener('keydown', onKeydown)
        unlock()
        previous?.focus()
        previous = null
      }
    },
    { immediate: true },
  )

  onBeforeUnmount(() => {
    document.removeEventListener('keydown', onKeydown)
    unlock()
  })
}
