<script setup lang="ts">
import { useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const router = useRouter()

function logout(): void {
  auth.logout()
  router.push({ name: 'login' })
}

const NAV = [
  { name: 'chat', label: '问答', icon: '💬' },
  { name: 'documents', label: '知识库', icon: '📚' },
]
</script>

<template>
  <div class="flex h-full bg-base-950 text-slate-200">
    <!-- 左侧窄导航 -->
    <nav
      class="flex w-16 flex-col items-center gap-2 border-r border-white/[0.06] bg-base-900/80 py-4 backdrop-blur"
    >
      <div
        class="mb-4 flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-500 to-emerald-500 text-sm font-bold text-slate-950 shadow-lg shadow-cyan-500/20"
      >
        KB
      </div>
      <router-link
        v-for="item in NAV"
        :key="item.name"
        :to="{ name: item.name }"
        class="flex w-14 flex-col items-center gap-1 rounded-xl py-2 text-xs text-slate-400 transition hover:bg-white/5 hover:text-slate-200"
        :class="{ 'bg-cyan-400/10 text-cyan-300 hover:bg-cyan-400/10': $route.name === item.name }"
      >
        <span class="text-lg leading-none">{{ item.icon }}</span>
        {{ item.label }}
      </router-link>
      <router-link
        v-if="auth.user?.is_superuser"
        to="/admin"
        class="mt-auto flex w-14 flex-col items-center gap-1 rounded-xl py-2 text-xs text-slate-400 transition hover:bg-white/5 hover:text-slate-200"
        :class="{ 'bg-cyan-400/10 text-cyan-300 hover:bg-cyan-400/10': $route.name === 'admin' }"
      >
        <span class="text-lg leading-none">⚙️</span>
        管理
      </router-link>
    </nav>

    <div class="flex min-w-0 flex-1 flex-col">
      <header
        class="flex h-14 shrink-0 items-center justify-between border-b border-white/[0.06] bg-base-900/80 px-6 backdrop-blur"
      >
        <h1 class="text-sm font-semibold text-slate-200">KB Agent 企业智能助手</h1>
        <div class="flex items-center gap-3 text-sm">
          <span class="text-slate-400">
            {{ auth.user?.display_name }}
            <span class="text-slate-500">（{{ auth.user?.username }}）</span>
          </span>
          <span
            v-if="auth.user?.is_superuser"
            class="rounded-full bg-amber-400/10 px-2 py-0.5 text-xs text-amber-300 ring-1 ring-amber-400/20"
            >管理员</span
          >
          <button
            class="rounded-lg border border-white/10 px-3 py-1.5 text-slate-300 transition hover:border-white/20 hover:bg-white/5"
            @click="logout"
          >
            退出登录
          </button>
        </div>
      </header>
      <main class="min-h-0 flex-1"><router-view /></main>
    </div>
  </div>
</template>
