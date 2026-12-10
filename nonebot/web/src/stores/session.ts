import { defineStore } from 'pinia'

export type SessionState = {
  csrf: string
  mustChange: boolean
  loaded: boolean
  authenticated: boolean
}

export const useSessionStore = defineStore('session', {
  state: (): SessionState => ({
    csrf: '',
    mustChange: false,
    loaded: false,
    authenticated: false,
  }),
  actions: {
    reset() {
      this.csrf = ''
      this.mustChange = false
      this.authenticated = false
    },
    set(data: { csrf?: string; must_change?: boolean }) {
      this.csrf = data.csrf ?? ''
      this.mustChange = Boolean(data.must_change)
      this.authenticated = Boolean(data.csrf)
      this.loaded = true
    },
  },
})
