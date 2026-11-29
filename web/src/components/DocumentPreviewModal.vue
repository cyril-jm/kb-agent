<script setup lang="ts">
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import * as docsApi from '@/api/documents'
import type { DocumentItem } from '@/types'

/** 传入文档 id 即可：组件自行拉取元信息与原始文件。为 null 时关闭。 */
const props = defineProps<{ documentId: string | null }>()
const emit = defineEmits<{ close: [] }>()

const doc = ref<DocumentItem | null>(null)
const loading = ref(false)
const error = ref('')
const objectUrl = ref<string | null>(null)
const textContent = ref('')

const CLEARANCE_LABEL = { public: '公开', internal: '内部', confidential: '机密' } as const

const fileExt = computed(() => {
  const name = doc.value?.file_name ?? ''
  const idx = name.lastIndexOf('.')
  return idx >= 0 ? name.slice(idx).toLowerCase() : ''
})

type PreviewKind = 'pdf' | 'html' | 'markdown' | 'text' | 'unsupported'
const kind = computed<PreviewKind>(() => {
  const mime = doc.value?.mime_type ?? ''
  if (mime === 'application/pdf' || fileExt.value === '.pdf') return 'pdf'
  if (mime === 'text/html' || ['.html', '.htm'].includes(fileExt.value)) return 'html'
  if (mime === 'text/markdown' || fileExt.value === '.md') return 'markdown'
  if (mime === 'text/plain' || fileExt.value === '.txt') return 'text'
  return 'unsupported'
})

/** Markdown 文档复用问答气泡同款渲染管线。 */
const renderedMarkdown = computed(() => {
  if (kind.value !== 'markdown' || !textContent.value) return ''
  const html = marked.parse(textContent.value, { async: false, gfm: true, breaks: true })
  return DOMPurify.sanitize(html)
})

const sizeLabel = computed(() => {
  const size = doc.value?.size_bytes ?? 0
  return size >= 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(size / 1024)} KB`
})

function release(): void {
  if (objectUrl.value) {
    URL.revokeObjectURL(objectUrl.value)
    objectUrl.value = null
  }
}

watch(
  () => props.documentId,
  async (id) => {
    release()
    doc.value = null
    error.value = ''
    textContent.value = ''
    if (!id) return
    loading.value = true
    try {
      doc.value = await docsApi.getDocument(id)
      const blob = await docsApi.fetchDocumentFile(id)
      if (kind.value === 'markdown' || kind.value === 'text') {
        textContent.value = await blob.text()
      } else {
        objectUrl.value = URL.createObjectURL(blob)
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : '加载失败'
    } finally {
      loading.value = false
    }
  },
  { immediate: true },
)

/** 已加载过就直接复用现有 blob，否则重新拉一份专用于下载。 */
async function download(): Promise<void> {
  if (!doc.value) return
  let url = objectUrl.value
  let revoke = false
  if (!url) {
    try {
      url = URL.createObjectURL(await docsApi.fetchDocumentFile(doc.value.id))
    } catch {
      return
    }
    revoke = true
  }
  const a = document.createElement('a')
  a.href = url
  a.download = doc.value.file_name
  a.click()
  if (revoke) setTimeout(() => URL.revokeObjectURL(url as string), 1000)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') emit('close')
}

watch(
  () => props.documentId !== null,
  (open) => {
    if (open) document.addEventListener('keydown', onKeydown)
    else document.removeEventListener('keydown', onKeydown)
  },
)

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  release()
})
</script>

<template>
  <div
    v-if="documentId"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
    @click.self="emit('close')"
  >
    <div
      class="flex h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-base-850 shadow-2xl shadow-black/60 ring-1 ring-white/10"
    >
      <!-- 头部：标题 + 元信息 + 下载/关闭 -->
      <div class="flex shrink-0 items-center gap-3 border-b border-white/[0.06] px-5 py-3">
        <div class="min-w-0 flex-1">
          <p class="truncate text-sm font-semibold text-slate-100">
            {{ doc?.title ?? '文档预览' }}
          </p>
          <p class="mt-0.5 flex items-center gap-2 text-xs text-slate-500">
            <span class="truncate">{{ doc?.file_name }}</span>
            <template v-if="doc">
              <span>·</span>
              <span>{{ sizeLabel }}</span>
              <span>·</span>
              <span
                class="rounded px-1.5 py-0.5 text-[11px]"
                :class="
                  doc.clearance === 'confidential'
                    ? 'bg-red-500/10 text-red-300'
                    : doc.clearance === 'internal'
                      ? 'bg-amber-500/10 text-amber-300'
                      : 'bg-emerald-500/10 text-emerald-300'
                "
                >{{ CLEARANCE_LABEL[doc.clearance] }}</span
              >
            </template>
          </p>
        </div>
        <button
          class="rounded-lg px-2.5 py-1.5 text-xs text-slate-400 transition hover:bg-white/5 hover:text-cyan-300"
          @click="download"
        >
          下载
        </button>
        <button
          class="rounded-lg px-2 py-1.5 text-slate-500 transition hover:bg-white/5 hover:text-slate-200"
          title="关闭"
          @click="emit('close')"
        >
          ✕
        </button>
      </div>

      <!-- 内容区 -->
      <div class="min-h-0 flex-1 overflow-hidden bg-base-950">
        <p v-if="error" class="p-8 text-center text-sm text-red-400">{{ error }}</p>
        <div
          v-else-if="loading"
          class="flex h-full flex-col items-center justify-center gap-2 text-slate-500"
        >
          <span
            class="h-8 w-8 animate-spin rounded-full border-2 border-white/10 border-t-cyan-400"
          />
          <p class="text-xs">正在加载文档…</p>
        </div>

        <!-- PDF / HTML：浏览器原生渲染 -->
        <iframe
          v-else-if="objectUrl && (kind === 'pdf' || kind === 'html')"
          :src="objectUrl"
          class="h-full w-full border-0"
          :title="doc?.title ?? '文档预览'"
        />

        <!-- Markdown：与问答回答一致的渲染 -->
        <div
          v-else-if="kind === 'markdown'"
          class="prose prose-sm prose-invert max-w-none h-full overflow-y-auto px-6 py-5"
        >
          <!-- 内容经过 DOMPurify 消毒 -->
          <!-- eslint-disable-next-line vue/no-v-html -->
          <div v-html="renderedMarkdown" />
        </div>

        <!-- 纯文本 -->
        <pre
          v-else-if="kind === 'text'"
          class="h-full overflow-auto px-6 py-5 text-xs leading-6 text-slate-300 whitespace-pre-wrap"
          >{{ textContent }}</pre
        >

        <!-- docx/pptx/xlsx 等暂不支持在线渲染，引导下载 -->
        <div v-else class="flex h-full flex-col items-center justify-center gap-3 text-slate-500">
          <div class="flex h-14 w-14 items-center justify-center rounded-2xl bg-white/5 text-2xl">
            📄
          </div>
          <p class="text-sm">该格式暂不支持在线预览</p>
          <button
            class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-xs font-semibold text-slate-950 transition hover:brightness-110"
            @click="download"
          >
            下载后查看
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
