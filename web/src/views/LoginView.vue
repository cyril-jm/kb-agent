<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const router = useRouter()

const username = ref('')
const password = ref('')
const error = ref('')
const submitting = ref(false)

async function submit(): Promise<void> {
  if (!username.value || !password.value || submitting.value) return
  submitting.value = true
  error.value = ''
  try {
    await auth.login(username.value, password.value)
    router.push({ name: 'chat' })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '登录失败'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div
    class="flex h-full items-center justify-center bg-gradient-to-br from-base-950 via-[#0d1830] to-[#0a1f2e]"
  >
    <div
      class="w-96 rounded-2xl border border-white/10 bg-white/[0.04] p-8 shadow-2xl shadow-black/40 backdrop-blur-xl"
    >
      <div class="mb-8 flex flex-col items-center gap-3">
        <div
          class="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-cyan-500 to-emerald-500 text-lg font-bold text-slate-950 shadow-lg shadow-cyan-500/25"
        >
          KB
        </div>
        <div class="text-center">
          <h1 class="text-lg font-semibold text-slate-100">KB Agent 企业智能助手</h1>
          <p class="mt-1 text-sm text-slate-500">登录后按权限检索与提问</p>
        </div>
      </div>

      <form class="flex flex-col gap-4" @submit.prevent="submit">
        <label class="flex flex-col gap-1.5">
          <span class="text-sm text-slate-400">用户名</span>
          <input
            v-model="username"
            autocomplete="username"
            class="rounded-lg border border-white/10 bg-white/5 px-3 py-2.5 text-sm text-slate-100 placeholder-slate-600 outline-none transition focus:border-cyan-400/60 focus:ring-2 focus:ring-cyan-400/10"
            placeholder="如 bob"
          />
        </label>
        <label class="flex flex-col gap-1.5">
          <span class="text-sm text-slate-400">密码</span>
          <input
            v-model="password"
            type="password"
            autocomplete="current-password"
            class="rounded-lg border border-white/10 bg-white/5 px-3 py-2.5 text-sm text-slate-100 placeholder-slate-600 outline-none transition focus:border-cyan-400/60 focus:ring-2 focus:ring-cyan-400/10"
            placeholder="演示环境默认 kb-agent-demo"
            @keydown.enter="submit"
          />
        </label>
        <p v-if="error" class="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-300">
          {{ error }}
        </p>
        <button
          type="submit"
          :disabled="submitting || !username || !password"
          class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 py-2.5 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {{ submitting ? '登录中…' : '登 录' }}
        </button>
      </form>
    </div>
  </div>
</template>
