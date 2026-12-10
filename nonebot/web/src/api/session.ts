import { api } from './client'
import type { SessionResponse } from './types'

export async function loadSession(): Promise<SessionResponse> {
  return api<SessionResponse>('/api/session')
}

export async function login(password: string): Promise<SessionResponse> {
  return api<SessionResponse>('/api/login', { method: 'POST', body: { password } })
}

export async function setupPassword(password: string, confirm: string): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>('/api/setup-password', {
    method: 'POST',
    body: { password, confirm },
  })
}

export async function logout(): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>('/api/logout', { method: 'POST' })
}
