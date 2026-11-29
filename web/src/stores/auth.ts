import { defineStore } from 'pinia'
import { ref } from 'vue'

import * as authApi from '@/api/auth'
import { getToken, setToken } from '@/api/client'
import type { CurrentUser } from '@/types'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<CurrentUser | null>(null)
  const loading = ref(false)
  // 防重入：路由守卫与 App 挂载可能并发调用 bootstrap，共享同一个请求
  let bootstrapPromise: Promise<void> | null = null

  function bootstrap(): Promise<void> {
    if (!getToken()) return Promise.resolve()
    if (!bootstrapPromise) {
      bootstrapPromise = (async () => {
        loading.value = true
        try {
          user.value = await authApi.me()
        } catch {
          setToken(null)
          user.value = null
        } finally {
          loading.value = false
          bootstrapPromise = null
        }
      })()
    }
    return bootstrapPromise
  }

  async function login(username: string, password: string): Promise<void> {
    const token = await authApi.login(username, password)
    setToken(token)
    user.value = await authApi.me()
  }

  function logout(): void {
    setToken(null)
    user.value = null
  }

  return { user, loading, bootstrap, login, logout }
})
