<script setup lang="ts">
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed, nextTick, ref } from 'vue'

import ThinkingCard, { type ProcessStep } from '@/components/chat/ThinkingCard.vue'
import type { Citation } from '@/types'

const props = defineProps<{
  role: 'user' | 'assistant'
  content: string
  steps?: ProcessStep[]
  citations?: Citation[]
  streaming?: boolean
  error?: string
}>()

const emit = defineEmits<{ openDocument: [documentId: string] }>()

const highlightedRef = ref<number | null>(null)

/** Markdown 渲染 → [Cn] 替换为可点击角标 → 消毒。 */
const rendered = computed(() => {
  if (props.role !== 'assistant' || !props.content) return ''
  const html = marked.parse(props.content, { async: false, gfm: true, breaks: true })
  // 先做角标替换再消毒：插入的是受控的 sup 结构，DOMPurify 允许 sup/data-ref
  const withRefs = html.replace(
    /\[C(\d+)\]/g,
    '<sup class="citation-ref" data-ref="$1">$1</sup>',
  )
  return DOMPurify.sanitize(withRefs, { ADD_ATTR: ['data-ref'] })
})

/** 按文件扩展名取来源卡片的图标文案与配色（对齐横幅视觉）。 */
function extBadge(fileName: string): { label: string; cls: string } {
  const ext = fileName.slice(fileName.lastIndexOf('.') + 1).toLowerCase()
  if (ext === 'pdf') return { label: 'PDF', cls: 'bg-red-500 text-white' }
  if (ext === 'docx' || ext === 'doc') return { label: 'W', cls: 'bg-blue-600 text-white' }
  if (ext === 'md' || ext === 'markdown') return { label: 'MD', cls: 'bg-violet-500 text-white' }
  if (ext === 'xls' || ext === 'xlsx') return { label: 'XLS', cls: 'bg-emerald-600 text-white' }
  if (ext === 'ppt' || ext === 'pptx') return { label: 'PPT', cls: 'bg-orange-500 text-white' }
  if (ext === 'html' || ext === 'htm') return { label: 'WEB', cls: 'bg-sky-600 text-white' }
  return { label: 'TXT', cls: 'bg-slate-500 text-white' }
}

/** 角标点击：滚动到对应来源卡片并高亮。 */
async function jumpToCitation(index: number): Promise<void> {
  highlightedRef.value = index
  await nextTick()
  document
    .querySelectorAll(`[data-citation="${index}"]`)
    .forEach((el) => el.scrollIntoView({ behavior: 'smooth', block: 'nearest' }))
  setTimeout(() => {
    highlightedRef.value = null
  }, 1600)
}

/** v-html 内的角标无法直接绑定事件，在气泡上做事件委托。 */
function onBubbleClick(event: Event): void {
  const refEl = (event.target as HTMLElement).closest('.citation-ref')
  if (refEl) jumpToCitation(Number((refEl as HTMLElement).dataset.ref))
}
</script>

<template>
  <div class="flex gap-3" :class="role === 'user' ? 'flex-row-reverse' : ''">
    <div
      class="flex h-8 w-8 shrink-0 select-none items-center justify-center rounded-full text-sm"
      :class="role === 'user' ? 'bg-blue-600 text-white' : 'bg-gradient-to-br from-cyan-500 to-emerald-500 text-slate-950'"
    >
      {{ role === 'user' ? '我' : 'KB' }}
    </div>

    <div class="flex max-w-[82%] flex-col gap-1" :class="role === 'user' ? 'items-end' : ''">
      <ThinkingCard v-if="role === 'assistant' && steps?.length" :steps="steps" :live="!!streaming" />

      <!-- 用户消息：纯文本 -->
      <div
        v-if="role === 'user'"
        class="whitespace-pre-wrap rounded-2xl bg-blue-600 px-4 py-2.5 text-sm leading-6 text-white"
      >
        {{ content }}
        <span
          v-if="streaming"
          class="ml-0.5 inline-block h-4 w-0.5 animate-pulse rounded bg-white/70 align-middle"
        />
      </div>

      <!-- 助手消息：Markdown 渲染 -->
      <div
        v-else
        class="prose prose-sm prose-invert max-w-none rounded-2xl bg-white/[0.06] px-4 py-3 text-sm leading-6 text-slate-200 ring-1 ring-white/10 backdrop-blur"
        :class="streaming ? 'min-h-[44px]' : ''"
        @click="onBubbleClick"
      >
        <template v-if="content">
          <!-- eslint-disable-next-line vue/no-v-html —— 内容已经过 DOMPurify 消毒 -->
          <div v-html="rendered" />
          <span
            v-if="streaming"
            class="ml-0.5 inline-block h-4 w-0.5 animate-pulse rounded bg-slate-400 align-middle"
          />
        </template>
        <span v-else-if="streaming" class="inline-flex gap-1 py-1">
          <span class="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500 [animation-delay:0ms]" />
          <span class="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500 [animation-delay:150ms]" />
          <span class="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-500 [animation-delay:300ms]" />
        </span>
      </div>

      <p v-if="error" class="rounded-lg bg-red-500/10 px-3 py-1.5 text-xs text-red-300">{{ error }}</p>

      <!-- 引用来源：文件类型卡片，点击预览原文 -->
      <div v-if="citations?.length" class="flex flex-col gap-1.5">
        <div class="flex items-center gap-1.5 text-xs text-slate-400">
          <svg
            class="h-3 w-3"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              d="M10.5 13.5a3 3 0 0 1 0-4.243l3-3a3 3 0 1 1 4.243 4.243l-1.5 1.5M13.5 10.5a3 3 0 0 1 0 4.243l-3 3a3 3 0 1 1-4.243-4.243l1.5-1.5"
            />
          </svg>
          引用来源（{{ citations.length }}）
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="c in citations"
            :key="c.index"
            :data-citation="c.index"
            class="group flex items-center gap-2.5 rounded-xl bg-white/[0.06] px-3 py-2.5 text-left ring-1 transition"
            :class="
              highlightedRef === c.index
                ? 'bg-cyan-400/10 ring-2 ring-cyan-400/60'
                : 'ring-white/10 hover:bg-white/10'
            "
            title="点击预览文档"
            @click="emit('openDocument', c.document_id)"
          >
            <span
              class="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[10px] font-bold tracking-wide"
              :class="extBadge(c.file_name).cls"
            >
              {{ extBadge(c.file_name).label }}
            </span>
            <span class="min-w-0">
              <span class="block max-w-[200px] truncate text-sm font-medium text-slate-100">{{
                c.file_name || c.title
              }}</span>
              <span class="block text-xs text-slate-400">
                第 {{ c.page_start ?? '—' }} 页
                <span v-if="highlightedRef === c.index" class="ml-1 text-cyan-300">· 引用自 [C{{ c.index }}]</span>
              </span>
            </span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
@reference "@/style.css";

/* 角标：v-html 内的元素无法用 scoped attribute 选择器命中，用 :deep */
:deep(.citation-ref) {
  @apply mx-0.5 inline-block cursor-pointer rounded bg-cyan-400/10 px-1 text-xs font-medium text-cyan-300 no-underline transition hover:bg-cyan-400/25;
}
/* Markdown 内的表格与代码在气泡里更紧凑 */
:deep(table) {
  @apply my-2 block max-w-full overflow-x-auto text-xs;
}
:deep(th),
:deep(td) {
  @apply border border-white/10 px-2 py-1;
}
:deep(h1),
:deep(h2),
:deep(h3) {
  @apply mt-3 mb-1.5 font-semibold;
}
:deep(ul),
:deep(ol) {
  @apply my-1;
}
:deep(code) {
  @apply rounded bg-cyan-400/10 px-1 py-0.5 text-xs text-cyan-200;
}
:deep(pre) {
  @apply my-2 rounded-lg bg-black/30 p-3 text-xs;
}
</style>
