import { reactive } from 'vue'

export type ConfirmOptions = {
  title: string
  message: string
  confirmText?: string
  cancelText?: string
  danger?: boolean
}

type ConfirmState = {
  open: boolean
  options: ConfirmOptions
  resolver: ((value: boolean) => void) | null
}

export const confirmState = reactive<ConfirmState>({
  open: false,
  options: { title: '', message: '' },
  resolver: null,
})

export function useConfirm() {
  function ask(options: ConfirmOptions): Promise<boolean> {
    if (confirmState.resolver) confirmState.resolver(false)
    confirmState.options = options
    confirmState.open = true
    const { promise, resolve } = Promise.withResolvers<boolean>()
    confirmState.resolver = resolve
    return promise
  }

  function resolve(value: boolean) {
    confirmState.open = false
    const resolver = confirmState.resolver
    confirmState.resolver = null
    resolver?.(value)
  }

  return { ask, resolve }
}
