<script setup lang="ts">
import { ref } from 'vue'

export interface ProcessStep {
  id: string
  kind: 'analysis' | 'retrieve' | 'grade' | 'generate'
  label: string
  status: 'running' | 'done'
  detail: string
  /** 展开区的行（如检索命中的来源列表） */
  rows?: string[]
}

const props = defineProps<{ steps: ProcessStep[]; live: boolean }>()

// 检索与推理过程默认展开，用户可手动收起
const expanded = ref(true)
void props
</script>

<template>
  <div
    v-if="steps.length"
    class="mb-2 overflow-hidden rounded-xl border border-white/10 bg-white/[0.04]"
  >
    <button
      class="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-slate-400 transition hover:bg-white/5"
      @click="expanded = !expanded"
    >
      <span v-if="live" class="relative flex h-4 w-4 shrink-0">
        <span
          class="absolute inline-flex h-full w-full animate-ping rounded-full bg-cyan-400 opacity-60"
        />
        <span class="relative inline-flex h-4 w-4 rounded-full border-2 border-cyan-400 border-t-transparent [animation:spin_0.8s_linear_infinite]" />
      </span>
      <svg
        v-else
        class="h-4 w-4 shrink-0 text-emerald-400"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2.5"
      >
        <path stroke-linecap="round" stroke-linejoin="round" d="m5 13 4 4L19 7" />
      </svg>
      <span class="font-medium">
        {{ live ? steps[steps.length - 1]?.label : '已完成检索与推理' }}
      </span>
      <svg
        class="ml-auto h-3.5 w-3.5 text-slate-500 transition-transform"
        :class="{ 'rotate-180': expanded }"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
      >
        <path stroke-linecap="round" stroke-linejoin="round" d="m6 9 6 6 6-6" />
      </svg>
    </button>

    <div v-if="expanded" class="border-t border-white/[0.08] px-3 py-2">
      <ol class="flex flex-col gap-2">
        <li v-for="step in steps" :key="step.id" class="text-sm">
          <div class="flex items-center gap-2">
            <span
              class="h-1.5 w-1.5 shrink-0 rounded-full"
              :class="step.status === 'done' ? 'bg-emerald-400' : 'animate-pulse bg-cyan-400'"
            />
            <span class="font-medium text-slate-300">{{ step.label }}</span>
            <span v-if="step.status === 'running'" class="text-xs text-cyan-300">进行中…</span>
          </div>
          <p v-if="step.detail" class="ml-3.5 mt-0.5 whitespace-pre-wrap text-xs leading-5 text-slate-500">
            {{ step.detail }}
          </p>
          <ul v-if="step.rows?.length" class="ml-3.5 mt-1 flex flex-col gap-1">
            <li
              v-for="(row, i) in step.rows"
              :key="i"
              class="rounded-md bg-white/5 px-2 py-1 text-xs text-slate-400 ring-1 ring-white/[0.06]"
            >
              {{ row }}
            </li>
          </ul>
        </li>
      </ol>
    </div>
  </div>
</template>
