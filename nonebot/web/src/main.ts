import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { normalizeLegacyHash } from './router/legacy-hash'
import { setCsrfProvider, setUnauthorizedHandler } from './api/client'
import { useSessionStore } from './stores/session'
import { useThemeStore } from './stores/theme'
import './style.css'

const legacy = normalizeLegacyHash(window.location.hash)
if (legacy.kind === 'legacy') {
  window.location.replace(legacy.href)
} else if (legacy.kind === 'v2' && window.location.hash !== legacy.hash) {
  window.location.hash = legacy.hash
}

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

const session = useSessionStore(pinia)
setCsrfProvider(() => session.csrf)
setUnauthorizedHandler(() => {
  session.reset()
  if (router.currentRoute.value.path !== '/login') {
    void router.push('/login')
  }
})

useThemeStore(pinia).load()

app.mount('#app')
