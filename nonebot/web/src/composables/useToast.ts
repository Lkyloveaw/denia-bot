import { reactive } from 'vue'

export type ToastTone = 'info' | 'success' | 'error'

export type ToastItem = {
  id: number
  message: string
  tone: ToastTone
}

const state = reactive<{ items: ToastItem[] }>({ items: [] })
let sequence = 0

export function useToast() {
  function push(message: string, tone: ToastTone = 'info') {
    const id = ++sequence
    state.items.push({ id, message, tone })
    window.setTimeout(() => dismiss(id), 4200)
    if (state.items.length > 4) state.items.splice(0, state.items.length - 4)
  }

  function dismiss(id: number) {
    const index = state.items.findIndex((item) => item.id === id)
    if (index >= 0) state.items.splice(index, 1)
  }

  return { items: state.items, push, dismiss }
}
