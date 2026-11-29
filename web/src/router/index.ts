import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue') },
    { path: '/', name: 'chat', component: () => import('@/views/ChatView.vue') },
    {
      path: '/documents',
      name: 'documents',
      component: () => import('@/views/DocumentsView.vue'),
    },
    {
      path: '/admin',
      name: 'admin',
      component: () => import('@/views/AdminView.vue'),
      meta: { adminOnly: true },
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  // 无条件等待会话恢复完成（bootstrap 内部防重入），避免与 App 挂载的恢复请求竞态
  await auth.bootstrap()
  if (to.name !== 'login' && !auth.user) {
    return { name: 'login' }
  }
  if (to.meta.adminOnly && !auth.user?.is_superuser) {
    return { name: 'chat' }
  }
  if (to.name === 'login' && auth.user) {
    return { name: 'chat' }
  }
  return true
})
