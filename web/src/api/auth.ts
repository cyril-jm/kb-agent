import { request } from './client'
import type { CurrentUser } from '@/types'

export async function login(username: string, password: string): Promise<string> {
  const body = new URLSearchParams({ username, password })
  const resp = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
  })
  if (!resp.ok) {
    const detail = await resp.json().catch(() => null)
    throw new Error(typeof detail?.detail === 'string' ? detail.detail : '登录失败')
  }
  const data = (await resp.json()) as { access_token: string }
  return data.access_token
}

export async function me(): Promise<CurrentUser> {
  return request<CurrentUser>('/auth/me')
}
