export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export type ApiInit = {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
}

let csrfProvider: () => string = () => ''
let unauthorizedHandler: (() => void) | null = null

export function setCsrfProvider(provider: () => string): void {
  csrfProvider = provider
}

export function setUnauthorizedHandler(handler: () => void): void {
  unauthorizedHandler = handler
}

export async function api<T>(
  path: string,
  init: ApiInit = {},
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  const method = init.method ?? 'GET'
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (init.body !== undefined) headers['Content-Type'] = 'application/json'
  if (method !== 'GET') {
    const csrf = csrfProvider()
    if (csrf) headers['X-CSRF-Token'] = csrf
  }
  const response = await fetchImpl(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
    signal: init.signal,
  })
  if (response.status === 401) {
    unauthorizedHandler?.()
    throw new ApiError(401, '请登录')
  }
  const raw = await response.text()
  let data: unknown = null
  if (raw) {
    try {
      data = JSON.parse(raw)
    } catch {
      data = raw
    }
  }
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`
    if (data && typeof data === 'object' && 'detail' in data) {
      detail = String(data.detail)
    }
    throw new ApiError(response.status, detail)
  }
  return data as T
}

export type Api = {
  get<T>(path: string, signal?: AbortSignal): Promise<T>
  post<T>(path: string, body?: unknown): Promise<T>
}

export const defaultApi: Api = {
  get: (path, signal) => api(path, { signal }),
  post: (path, body) => api(path, { method: 'POST', body }),
}
