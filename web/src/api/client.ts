/** 统一的 API 客户端：自动带 token、统一错误、401 跳登录。 */

const BASE = '/api/v1'
const TOKEN_KEY = 'kb_token'

export class ApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
}

export async function request<T>(
  path: string,
  options: RequestInit & { json?: unknown } = {},
): Promise<T> {
  const { json, headers, ...rest } = options
  const resp = await fetch(`${BASE}${path}`, {
    ...rest,
    headers: {
      ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}),
      ...headers,
    },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  })
  if (resp.status === 401) {
    setToken(null)
    window.location.href = '/login'
    throw new ApiError(401, 'unauthorized', '登录已过期')
  }
  if (!resp.ok) {
    const detail = await resp.json().catch(() => null)
    const message =
      typeof detail?.detail === 'string'
        ? detail.detail
        : (detail?.detail?.[0]?.msg ?? `请求失败（${resp.status}）`)
    throw new ApiError(resp.status, detail?.code ?? '', message)
  }
  if (resp.status === 204) return undefined as T
  return (await resp.json()) as T
}

export async function upload<T>(path: string, form: FormData): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
    body: form,
  })
  if (!resp.ok) {
    const detail = await resp.json().catch(() => null)
    const message =
      typeof detail?.detail === 'string'
        ? detail.detail
        : (detail?.detail?.[0]?.msg ?? `上传失败（${resp.status}）`)
    throw new ApiError(resp.status, '', message)
  }
  return (await resp.json()) as T
}

/** 二进制响应（文件预览/下载）：错误时仍按 JSON 解析 detail。 */
export async function requestBlob(path: string): Promise<Blob> {
  const resp = await fetch(`${BASE}${path}`, {
    headers: getToken() ? { Authorization: `Bearer ${getToken()}` } : {},
  })
  if (resp.status === 401) {
    setToken(null)
    window.location.href = '/login'
    throw new ApiError(401, 'unauthorized', '登录已过期')
  }
  if (!resp.ok) {
    const detail = await resp.json().catch(() => null)
    const message =
      typeof detail?.detail === 'string'
        ? detail.detail
        : (detail?.detail?.[0]?.msg ?? `请求失败（${resp.status}）`)
    throw new ApiError(resp.status, detail?.code ?? '', message)
  }
  return await resp.blob()
}
