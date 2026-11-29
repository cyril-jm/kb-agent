<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'

import AppLayout from '@/components/AppLayout.vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const bare = computed(() => route.name === 'login')

onMounted(() => auth.bootstrap())
</script>

<template>
  <router-view v-if="bare" />
  <AppLayout v-else>
    <router-view />
  </AppLayout>
</template>
