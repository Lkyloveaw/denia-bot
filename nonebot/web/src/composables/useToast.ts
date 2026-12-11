import { reactive } from 'vue'

export type ToastTone = 'info' | 'success' | 'error'

export type ToastItem = {
  id: number
  message: string
  tone: ToastTone
}

const state = reactive<{ items: ToastItem[] }>({ items: [] })
let sequence = 0

const MAX_VISIBLE = 3
const TOAST_TTL = 4000

export function useToast() {
  function push(message: string, tone: ToastTone = 'info') {
    if (!message || state.items.some((item) => item.message === message)) return
    const id = ++sequence
    state.items.push({ id, message, tone })
    while (state.items.length > MAX_VISIBLE) state.items.shift()
    window.setTimeout(() => dismiss(id), TOAST_TTL)
  }

  function dismiss(id: number) {
    const index = state.items.findIndex((item) => item.id === id)
    if (index >= 0) state.items.splice(index, 1)
  }

  return { items: state.items, push, dismiss }
}
