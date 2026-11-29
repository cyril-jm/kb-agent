<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue'

import ChatMessage from '@/components/chat/ChatMessage.vue'
import DocumentPreviewModal from '@/components/DocumentPreviewModal.vue'
import type { ProcessStep } from '@/components/chat/ThinkingCard.vue'
import * as chatApi from '@/api/chat'
import * as docsApi from '@/api/documents'
import { useAuthStore } from '@/stores/auth'
import type { ChatEvent, ChatSession, Citation, Space } from '@/types'

const auth = useAuthStore()

/** 行内重命名输入框自动聚焦 */
const vFocus = { mounted: (el: HTMLInputElement) => el.focus() }

interface ChatMessageVM {
  id: string
  role: 'user' | 'assistant'
  content: string
  steps: ProcessStep[]
  citations: Citation[]
  streaming: boolean
  error?: string
}

const spaces = ref<Space[]>([])
const sessions = ref<ChatSession[]>([])
const activeSessionId = ref<string | null>(null)
const messages = ref<ChatMessageVM[]>([])
const input = ref('')
const sending = ref(false)
const listEl = ref<HTMLElement | null>(null)
const creating = ref(false)

const canSend = computed(() => input.value.trim().length > 0 && !sending.value)

// ---- 引用文档预览 ----
const previewDocId = ref<string | null>(null)

onMounted(async () => {
  spaces.value = await docsApi.listSpaces().catch(() => [])
  await reloadSessions()
  if (sessions.value.length) await openSession(sessions.value[0].id)
})

async function reloadSessions(): Promise<void> {
  sessions.value = await chatApi.listSessions()
}

async function newSession(): Promise<void> {
  if (creating.value || !spaces.value.length) return
  creating.value = true
  try {
    // 新会话默认带全部可见空间，问答时按当前用户的可见范围过滤
    const session = await chatApi.createSession(spaces.value.map((s) => s.id))
    sessions.value.unshift(session)
    await openSession(session.id)
  } finally {
    creating.value = false
  }
}

async function openSession(sessionId: string): Promise<void> {
  if (activeSessionId.value === sessionId) return
  activeSessionId.value = sessionId
  messages.value = []
  // 一轮 = 一条用户消息 + 一条助手回答（ChatTurnOut 的 user_message / assistant_message）
  const turns = await chatApi.listTurns(sessionId).catch(() => [])
  for (const turn of turns) {
    messages.value.push({
      id: `${turn.id}-u`,
      role: 'user',
      content: turn.user_message,
      steps: [],
      citations: [],
      streaming: false,
    })
    if (turn.assistant_message) {
      messages.value.push({
        id: `${turn.id}-a`,
        role: 'assistant',
        content: turn.assistant_message,
        steps: [],
        citations: (turn.citations as unknown as Citation[]) ?? [],
        streaming: false,
      })
    }
  }
  await nextTick()
  scrollBottom(true)
}

async function removeSession(session: ChatSession): Promise<void> {
  if (!confirm(`删除会话「${session.title ?? session.id.slice(0, 8)}」？`)) return
  await chatApi.deleteSession(session.id)
  sessions.value = sessions.value.filter((s) => s.id !== session.id)
  if (activeSessionId.value === session.id) {
    activeSessionId.value = null
    messages.value = []
    if (sessions.value.length) await openSession(sessions.value[0].id)
  }
}

// ---- 会话重命名 ----
const renamingId = ref<string | null>(null)
const renameText = ref('')

function startRename(session: ChatSession): void {
  renamingId.value = session.id
  renameText.value = session.title || ''
}

async function commitRename(session: ChatSession): Promise<void> {
  const title = renameText.value.trim()
  renamingId.value = null
  if (!title || title === session.title) return
  const updated = await chatApi.renameSession(session.id, title)
  sessions.value = sessions.value.map((s) => (s.id === session.id ? updated : s))
}

/** 用户没有向上翻页（或显式强制）时才跟随滚动到底部，流式过程中不抢滚动条。 */
function isNearBottom(): boolean {
  const el = listEl.value
  if (!el) return true
  return el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

function scrollBottom(force = false): void {
  if (!force && !isNearBottom()) return
  listEl.value?.scrollTo({ top: listEl.value.scrollHeight, behavior: 'smooth' })
}

/** 把 SSE 事件流映射成消息的过程卡片与正文。 */
function handleEvent(msg: ChatMessageVM, event: ChatEvent): void {
  const steps = msg.steps
  if (event.event === 'status') {
    const stage = event.data.stage
    const round = event.data.round
    if (stage === 'analyze') {
      steps.push({
        id: `${steps.length}-analyze`,
        kind: 'analysis',
        label: '理解问题',
        status: 'running',
        detail: '',
      })
    } else if (stage === 'retrieve') {
      steps.push({
        id: `${steps.length}-retrieve-${round ?? 1}`,
        kind: 'retrieve',
        label: round && round > 1 ? `改写后再次检索（第 ${round} 轮）` : '检索知识库',
        status: 'running',
        detail: '',
      })
    } else if (stage === 'grade') {
      steps.push({
        id: `${steps.length}-grade-${round ?? 1}`,
        kind: 'grade',
        label: '切题评估',
        status: 'running',
        detail: '',
      })
    } else if (stage === 'generate') {
      steps.push({
        id: `${steps.length}-generate`,
        kind: 'generate',
        label: '组织回答',
        status: 'running',
        detail: '',
      })
    }
  } else if (event.event === 'analysis') {
    const step = steps.find((s) => s.kind === 'analysis')
    if (step) {
      const intentLabel =
        event.data.intent === 'kb_qa'
          ? '知识库问答'
          : event.data.intent === 'chitchat'
            ? '闲聊'
            : event.data.intent
      step.detail = `意图：${intentLabel}；检索问题：${event.data.standalone_question}`
    }
  } else if (event.event === 'retrieval') {
    const running = [...steps].reverse().find((s) => s.kind === 'retrieve' && s.status === 'running')
    if (running) {
      running.status = 'done'
      running.detail = `命中 ${event.data.hits.length} 条候选`
      running.rows = event.data.hits.map(
        (h) => `《${h.title}》 ${h.heading_path.join(' › ')}`,
      )
    }
  } else if (event.event === 'grade') {
    const running = [...steps].reverse().find((s) => s.kind === 'grade' && s.status === 'running')
    if (running) {
      running.status = 'done'
      running.detail = event.data.sufficient
        ? `资料充分：${event.data.reason}`
        : `资料不足：${event.data.reason}`
    }
  } else if (event.event === 'token') {
    const running = steps.find((s) => s.kind === 'generate')
    if (running && running.status === 'running') running.status = 'done'
    msg.content += event.data.text
  } else if (event.event === 'done') {
    msg.citations = event.data.citations
    msg.streaming = false
    for (const s of steps) s.status = 'done'
  } else if (event.event === 'error') {
    msg.streaming = false
    msg.error = event.data.message
  }
}

async function send(): Promise<void> {
  const content = input.value.trim()
  if (!content || sending.value) return
  let sessionId = activeSessionId.value
  if (!sessionId) {
    await newSession()
    sessionId = activeSessionId.value
    if (!sessionId) return
  }

  input.value = ''
  sending.value = true
  messages.value.push({
    id: `u-${Date.now()}`,
    role: 'user',
    content,
    steps: [],
    citations: [],
    streaming: false,
  })
  // 必须用 reactive 包裹：push 进 ref 数组后局部变量仍指向 raw 对象，
  // 直接变更不会触发代理，流式事件全程不重渲染，最后一次性蹦出
  const assistant = reactive<ChatMessageVM>({
    id: `a-${Date.now()}`,
    role: 'assistant',
    content: '',
    steps: [],
    citations: [],
    streaming: true,
  })
  messages.value.push(assistant)
  await nextTick()
  scrollBottom(true)

  try {
    await chatApi.sendMessage(sessionId, content, {
      onEvent: (event) => {
        // 先记录当前是否贴底，再套用事件；用户已上翻时不自动拽底
        const stick = isNearBottom()
        handleEvent(assistant, event)
        void nextTick(() => {
          if (stick) scrollBottom(true)
        })
      },
    })
  } catch (err) {
    assistant.streaming = false
    assistant.error = err instanceof Error ? err.message : '发送失败'
  } finally {
    sending.value = false
    await reloadSessions()
    scrollBottom()
  }
}
</script>

<template>
  <div class="flex h-full">
    <!-- 会话栏 -->
    <aside class="flex w-64 shrink-0 flex-col border-r border-white/[0.06] bg-base-900">
      <div class="p-3">
        <button
          class="w-full rounded-xl bg-gradient-to-r from-cyan-500 to-teal-400 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
          :disabled="creating"
          @click="newSession"
        >
          + 新建会话
        </button>
      </div>
      <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <div
          v-for="s in sessions"
          :key="s.id"
          class="group relative mb-1 rounded-xl transition"
          :class="s.id === activeSessionId ? 'bg-cyan-400/10 ring-1 ring-cyan-400/20' : 'hover:bg-white/5'"
        >
          <template v-if="renamingId === s.id">
            <input
              v-model="renameText"
              v-focus
              class="w-full rounded-xl border border-cyan-400/40 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/70"
              @keydown.enter.prevent="commitRename(s)"
              @keydown.esc="renamingId = null"
              @blur="commitRename(s)"
            />
          </template>
          <template v-else>
            <button
              class="w-full px-3 py-2.5 text-left text-sm"
              :class="s.id === activeSessionId ? 'text-cyan-200' : 'text-slate-400'"
              @click="openSession(s.id)"
            >
              <span class="block truncate">{{ s.title || `会话 ${s.id.slice(0, 8)}` }}</span>
            </button>
            <span
              class="absolute top-2 right-2 hidden items-center gap-1 text-xs group-hover:flex"
            >
              <button
                class="rounded px-1 py-0.5 text-slate-500 transition hover:bg-white/10 hover:text-cyan-300"
                title="重命名"
                @click.stop="startRename(s)"
              >
                ✎
              </button>
              <button
                class="rounded px-1 py-0.5 text-slate-500 transition hover:bg-white/10 hover:text-red-400"
                title="删除会话"
                @click.stop="removeSession(s)"
              >
                ✕
              </button>
            </span>
          </template>
        </div>
        <p v-if="!sessions.length" class="px-3 py-6 text-center text-xs text-slate-600">
          还没有会话，点击上方新建
        </p>
      </div>
    </aside>

    <!-- 聊天主区 -->
    <section class="flex min-w-0 flex-1 flex-col bg-base-950">
      <div ref="listEl" class="min-h-0 flex-1 overflow-y-auto px-6 py-6">
        <div
          v-if="!messages.length"
          class="flex h-full flex-col items-center justify-center gap-3 text-slate-600"
        >
          <div
            class="flex h-16 w-16 items-center justify-center rounded-3xl bg-gradient-to-br from-cyan-500 to-emerald-500 text-2xl font-bold text-slate-950 shadow-xl shadow-cyan-500/20"
          >
            KB
          </div>
          <p class="text-lg font-medium text-slate-500">对企业知识库提问，回答附带出处</p>
          <p class="text-sm text-slate-600">回答只基于当前账号可见范围内的文档</p>
        </div>

        <div v-else class="mx-auto flex max-w-3xl flex-col gap-6">
          <ChatMessage
            v-for="m in messages"
            :key="m.id"
            :role="m.role"
            :content="m.content"
            :steps="m.steps"
            :citations="m.citations"
            :streaming="m.streaming"
            :error="m.error"
            @open-document="previewDocId = $event"
          />
        </div>
      </div>

      <!-- 引用文档预览 -->
      <DocumentPreviewModal :document-id="previewDocId" @close="previewDocId = null" />

      <div class="shrink-0 border-t border-white/[0.06] bg-base-900 px-6 py-4">
        <div class="mx-auto flex max-w-3xl items-end gap-3">
          <textarea
            v-model="input"
            rows="1"
            class="max-h-40 min-h-[44px] flex-1 resize-none rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-sm text-slate-100 placeholder-slate-600 outline-none transition focus:border-cyan-400/60 focus:ring-2 focus:ring-cyan-400/10"
            placeholder="输入问题，Enter 发送 / Shift+Enter 换行"
            @keydown.enter.exact.prevent="send"
          />
          <button
            class="h-[44px] rounded-xl bg-gradient-to-r from-cyan-500 to-teal-400 px-5 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="!canSend"
            @click="send"
          >
            发送
          </button>
        </div>
        <p class="mx-auto mt-2 max-w-3xl text-xs text-slate-600">
          {{ auth.user?.display_name }} 的可见范围决定检索边界；越权内容不会进入模型
        </p>
      </div>
    </section>
  </div>
</template>
