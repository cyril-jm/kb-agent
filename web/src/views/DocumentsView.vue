<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import * as docsApi from '@/api/documents'
import DocumentPreviewModal from '@/components/DocumentPreviewModal.vue'
import type { ChunkItem, DocumentItem, Space, SpaceMember } from '@/types'

const spaces = ref<Space[]>([])
const activeSpaceId = ref<string | null>(null)
const documents = ref<DocumentItem[]>([])
const loading = ref(false)
const uploading = ref(false)
const error = ref('')
const spaceError = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const visibility = ref<'public' | 'department' | 'owner'>('public')
const showArchived = ref(false)

// 上传后的入库进度轮询
let pollTimer: ReturnType<typeof setInterval> | null = null

const STATUS_STYLES: Record<string, string> = {
  ready: 'bg-emerald-500/10 text-emerald-300',
  queued: 'bg-slate-500/10 text-slate-400',
  parsing: 'bg-cyan-500/10 text-cyan-300',
  chunking: 'bg-cyan-500/10 text-cyan-300',
  embedding: 'bg-cyan-500/10 text-cyan-300',
  failed: 'bg-red-500/10 text-red-300',
  archived: 'bg-amber-500/10 text-amber-300',
  awaiting_review: 'bg-violet-500/10 text-violet-300',
  rejected: 'bg-red-500/10 text-red-300',
}
const STATUS_LABELS: Record<string, string> = {
  ready: '已就绪',
  queued: '排队中',
  parsing: '解析中',
  chunking: '切分中',
  embedding: '向量化中',
  failed: '失败',
  archived: '已归档',
  awaiting_review: '待审核',
  rejected: '已驳回',
}
const VISIBILITY_LABELS: Record<string, string> = {
  public: '空间内公开',
  department: '仅本部门',
  owner: '仅本人',
}
const CLEARANCE_LABELS: Record<string, string> = {
  public: '公开',
  internal: '内部',
  confidential: '机密',
}
onMounted(async () => {
  await reloadSpaces()
  if (spaces.value.length) activeSpaceId.value = spaces.value[0].id
})

onBeforeUnmount(stopPolling)

watch(activeSpaceId, () => reload())
watch(showArchived, () => reload())

function stopPolling(): void {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

/** 有未就绪文档时每 3 秒刷新列表，全部到终态（就绪/失败/归档）后停止。 */
function startProgressPolling(): void {
  stopPolling()
  pollTimer = setInterval(() => {
    const pending = documents.value.some((d) =>
      ['queued', 'parsing', 'chunking', 'embedding'].includes(d.status),
    )
    if (!pending) {
      stopPolling()
      return
    }
    reload()
  }, 3000)
}

async function reloadSpaces(): Promise<void> {
  spaces.value = await docsApi.listSpaces().catch(() => [])
}

async function reload(): Promise<void> {
  if (!activeSpaceId.value) return
  loading.value = true
  error.value = ''
  try {
    const page = showArchived.value
      ? await docsApi.listArchived(activeSpaceId.value)
      : await docsApi.listDocuments(activeSpaceId.value)
    documents.value = page.items
  } catch (err) {
    error.value = err instanceof Error ? err.message : '加载失败'
  } finally {
    loading.value = false
  }
}

// ---- 上传与重试 ----

async function pickFiles(): Promise<void> {
  fileInput.value?.click()
}

async function onFilesChosen(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!files.length || !activeSpaceId.value) return
  uploading.value = true
  error.value = ''
  try {
    for (const file of files) {
      await docsApi.uploadDocument(activeSpaceId.value, file, visibility.value)
    }
    await reload()
    startProgressPolling()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '上传失败'
  } finally {
    uploading.value = false
  }
}

async function reprocess(doc: DocumentItem): Promise<void> {
  error.value = ''
  try {
    await docsApi.reprocessDocument(doc.id)
    await reload()
    startProgressPolling()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '重新解析失败'
  }
}

// ---- 文档编辑 / 归档 ----

const showDocEditor = ref(false)
const editingDoc = ref<DocumentItem | null>(null)
const savingDoc = ref(false)
const docForm = ref({
  title: '',
  visibility: 'public' as 'public' | 'department' | 'owner',
  clearance: 'internal' as 'public' | 'internal' | 'confidential',
})

function openDocEditor(doc: DocumentItem): void {
  editingDoc.value = doc
  docForm.value = {
    title: doc.title,
    visibility: doc.visibility,
    clearance: doc.clearance,
  }
  showDocEditor.value = true
}

async function saveDoc(): Promise<void> {
  if (!editingDoc.value) return
  savingDoc.value = true
  error.value = ''
  try {
    await docsApi.updateDocument(editingDoc.value.id, docForm.value)
    showDocEditor.value = false
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    savingDoc.value = false
  }
}

async function archive(doc: DocumentItem): Promise<void> {
  error.value = ''
  try {
    await docsApi.archiveDocument(doc.id)
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '归档失败'
  }
}

async function restore(doc: DocumentItem): Promise<void> {
  error.value = ''
  try {
    await docsApi.restoreDocument(doc.id)
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '恢复失败'
  }
}

async function remove(doc: DocumentItem): Promise<void> {
  if (!confirm(`删除文档「${doc.title}」？分块与索引会一并移除。`)) return
  await docsApi.deleteDocument(doc.id)
  await reload()
}

// ---- 分块查看 ----

const chunksFor = ref<DocumentItem | null>(null)
const chunks = ref<ChunkItem[]>([])
const chunksLoading = ref(false)

// ---- 原文预览 ----

const previewDocId = ref<string | null>(null)

async function openChunks(doc: DocumentItem): Promise<void> {
  chunksFor.value = doc
  chunks.value = []
  chunksLoading.value = true
  try {
    chunks.value = await docsApi.listChunks(doc.id)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '分块加载失败'
  } finally {
    chunksLoading.value = false
  }
}

// ---- 空间管理 ----

const showSpaceEditor = ref(false)
const editingSpace = ref<Space | null>(null)
const savingSpace = ref(false)
const spaceForm = ref({ name: '', slug: '', description: '', is_public: false })

function slugify(name: string): string {
  // 中文名称过滤后通常为空，回退成随机标识，用户可手动改成可读 slug
  const ascii = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
  return ascii || `kb-${Math.random().toString(36).slice(2, 8)}`
}

watch(
  () => spaceForm.value.name,
  (name) => {
    if (!editingSpace.value) spaceForm.value.slug = slugify(name)
  },
)

function openCreateSpace(): void {
  editingSpace.value = null
  spaceForm.value = { name: '', slug: '', description: '', is_public: true }
  showSpaceEditor.value = true
}

function openEditSpace(space: Space): void {
  editingSpace.value = space
  spaceForm.value = {
    name: space.name,
    slug: space.slug,
    description: space.description,
    is_public: space.is_public,
  }
  showSpaceEditor.value = true
}

async function saveSpace(): Promise<void> {
  savingSpace.value = true
  spaceError.value = ''
  try {
    if (editingSpace.value) {
      await docsApi.updateSpace(editingSpace.value.id, {
        name: spaceForm.value.name,
        description: spaceForm.value.description,
        is_public: spaceForm.value.is_public,
      })
    } else {
      const created = await docsApi.createSpace({
        slug: spaceForm.value.slug,
        name: spaceForm.value.name,
        description: spaceForm.value.description,
        is_public: spaceForm.value.is_public,
      })
      activeSpaceId.value = created.id
    }
    showSpaceEditor.value = false
    await reloadSpaces()
    if (!editingSpace.value) reload()
  } catch (err) {
    spaceError.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    savingSpace.value = false
  }
}

async function removeSpace(space: Space): Promise<void> {
  if (!confirm(`删除空间「${space.name}」？空间内的文档、分块与索引会一并删除，且不可恢复。`))
    return
  spaceError.value = ''
  try {
    await docsApi.deleteSpace(space.id)
    if (activeSpaceId.value === space.id) activeSpaceId.value = null
    await reloadSpaces()
    if (!activeSpaceId.value && spaces.value.length) activeSpaceId.value = spaces.value[0].id
    documents.value = []
    reload()
  } catch (err) {
    spaceError.value = err instanceof Error ? err.message : '删除失败（通常需要空间 Owner 角色）'
  }
}

// ---- 空间成员管理 ----

const membersFor = ref<Space | null>(null)
const members = ref<SpaceMember[]>([])
const membersLoading = ref(false)
const memberError = ref('')
const newMemberName = ref('')
const newMemberRole = ref<SpaceMember['role']>('viewer')
const foundUser = ref<{ id: string; username: string; display_name: string } | null>(null)
const memberSaving = ref(false)

async function openMembers(space: Space): Promise<void> {
  membersFor.value = space
  memberError.value = ''
  newMemberName.value = ''
  foundUser.value = null
  await reloadMembers()
}

async function reloadMembers(): Promise<void> {
  if (!membersFor.value) return
  membersLoading.value = true
  try {
    members.value = await docsApi.listMembers(membersFor.value.id)
  } catch (err) {
    memberError.value = err instanceof Error ? err.message : '成员加载失败'
  } finally {
    membersLoading.value = false
  }
}

async function lookupUser(): Promise<void> {
  if (!membersFor.value || !newMemberName.value.trim()) return
  memberError.value = ''
  foundUser.value = null
  try {
    foundUser.value = await docsApi.lookupUser(
      membersFor.value.id,
      newMemberName.value.trim(),
    )
  } catch {
    memberError.value = `用户 ${newMemberName.value.trim()} 不存在`
  }
}

async function addMember(): Promise<void> {
  if (!membersFor.value || !foundUser.value) return
  memberSaving.value = true
  memberError.value = ''
  try {
    await docsApi.addMember(membersFor.value.id, foundUser.value.id, newMemberRole.value)
    newMemberName.value = ''
    foundUser.value = null
    await reloadMembers()
  } catch (err) {
    memberError.value = err instanceof Error ? err.message : '添加失败'
  } finally {
    memberSaving.value = false
  }
}

async function changeRole(member: SpaceMember, role: SpaceMember['role']): Promise<void> {
  if (!membersFor.value || role === member.role) return
  memberError.value = ''
  try {
    await docsApi.updateMemberRole(membersFor.value.id, member.user_id, role)
    await reloadMembers()
  } catch (err) {
    memberError.value = err instanceof Error ? err.message : '角色修改失败'
  }
}

async function removeMember(member: SpaceMember): Promise<void> {
  if (!membersFor.value) return
  if (!confirm(`移除成员「${member.display_name}」？`)) return
  memberError.value = ''
  try {
    await docsApi.removeMember(membersFor.value.id, member.user_id)
    await reloadMembers()
  } catch (err) {
    memberError.value = err instanceof Error ? err.message : '移除失败'
  }
}

function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })
}
</script>

<template>
  <div class="flex h-full">
    <!-- 空间栏 -->
    <aside class="flex w-64 shrink-0 flex-col border-r border-white/[0.06] bg-base-900">
      <div class="flex items-center justify-between px-4 pt-4 pb-2">
        <p class="text-xs font-medium text-slate-500">知识空间</p>
        <button
          class="rounded-md px-1.5 text-lg leading-none text-slate-500 transition hover:bg-white/5 hover:text-cyan-300"
          title="新建空间"
          @click="openCreateSpace"
        >
          +
        </button>
      </div>
      <p v-if="spaceError" class="mx-3 mb-2 rounded-lg bg-red-500/10 px-2.5 py-1.5 text-xs text-red-300">
        {{ spaceError }}
      </p>
      <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <div
          v-for="s in spaces"
          :key="s.id"
          class="group mb-1 flex items-center rounded-xl transition"
          :class="s.id === activeSpaceId ? 'bg-cyan-400/10 ring-1 ring-cyan-400/20' : 'hover:bg-white/5'"
        >
          <button
            class="min-w-0 flex-1 px-3 py-2.5 text-left text-sm"
            :class="s.id === activeSpaceId ? 'text-cyan-200' : 'text-slate-300'"
            @click="activeSpaceId = s.id"
          >
            <span class="block truncate font-medium">{{ s.name }}</span>
            <span class="block truncate text-xs text-slate-500">
              {{ s.slug }}
              <span v-if="s.is_public" class="ml-1 rounded bg-white/10 px-1 py-px text-slate-400">公开</span>
            </span>
          </button>
          <!-- 悬浮操作组：参与常规 flex 布局占位，文字区自动收窄截断，避免覆盖空间名 -->
          <span class="hidden shrink-0 items-center gap-1 pr-2 text-xs group-hover:flex">
            <button
              class="rounded px-1 py-0.5 text-slate-500 transition hover:bg-white/10 hover:text-cyan-300"
              title="成员管理"
              @click.stop="openMembers(s)"
            >
              成员
            </button>
            <button
              class="rounded px-1 py-0.5 text-slate-500 transition hover:bg-white/10 hover:text-cyan-300"
              title="编辑空间"
              @click.stop="openEditSpace(s)"
            >
              编辑
            </button>
            <button
              class="rounded px-1 py-0.5 text-slate-500 transition hover:bg-white/10 hover:text-red-400"
              title="删除空间"
              @click.stop="removeSpace(s)"
            >
              删除
            </button>
          </span>
        </div>
      </div>
    </aside>

    <!-- 文档列表 -->
    <section class="flex min-w-0 flex-1 flex-col bg-base-950">
      <div class="flex items-center justify-between border-b border-white/[0.06] bg-base-900 px-6 py-3">
        <h2 class="text-sm font-semibold text-slate-200">文档资料</h2>
        <div class="flex items-center gap-3">
          <label class="flex items-center gap-1.5 text-xs text-slate-400">
            <input v-model="showArchived" type="checkbox" class="h-3.5 w-3.5 accent-cyan-500" />
            查看归档
          </label>
          <select
            v-model="visibility"
            class="rounded-lg border border-white/10 bg-white/5 px-2 py-1.5 text-xs text-slate-300 outline-none"
            title="新文档的可见性"
          >
            <option value="public">空间内公开</option>
            <option value="department">仅本部门</option>
            <option value="owner">仅本人</option>
          </select>
          <input
            ref="fileInput"
            type="file"
            multiple
            accept=".pdf,.docx,.pptx,.xlsx,.md,.txt,.html"
            class="hidden"
            @change="onFilesChosen"
          />
          <button
            class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
            :disabled="uploading || !activeSpaceId"
            @click="pickFiles"
          >
            {{ uploading ? '上传中…' : '上传文档' }}
          </button>
        </div>
      </div>

      <p v-if="error" class="mx-6 mt-3 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-300">
        {{ error }}
      </p>

      <div class="min-h-0 flex-1 overflow-y-auto p-6">
        <div v-if="loading" class="py-10 text-center text-sm text-slate-500">加载中…</div>
        <div v-else-if="!documents.length" class="py-16 text-center text-sm text-slate-600">
          {{ showArchived ? '没有已归档的文档' : '该空间还没有文档，点右上角上传' }}
        </div>
        <table v-else class="w-full text-sm">
          <thead>
            <tr class="text-left text-xs text-slate-500">
              <th class="px-3 py-2 font-medium">文档</th>
              <th class="px-3 py-2 font-medium">状态</th>
              <th class="px-3 py-2 font-medium">可见性</th>
              <th class="px-3 py-2 font-medium">密级</th>
              <th class="px-3 py-2 font-medium">分块</th>
              <th class="px-3 py-2 font-medium">上传时间</th>
              <th class="px-3 py-2 text-right font-medium">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="d in documents"
              :key="d.id"
              class="border-t border-white/[0.06] transition hover:bg-white/[0.03]"
            >
              <td class="px-3 py-3">
                <button
                  class="font-medium text-slate-200 transition hover:text-cyan-300"
                  title="点击预览"
                  @click="previewDocId = d.id"
                >
                  {{ d.title }}
                </button>
                <div class="text-xs text-slate-500">{{ d.file_name }}</div>
                <div v-if="d.status === 'failed' && d.status_error" class="mt-0.5 max-w-[320px] truncate text-xs text-red-400">
                  {{ d.status_error }}
                </div>
              </td>
              <td class="px-3 py-3">
                <span class="rounded-full px-2 py-0.5 text-xs" :class="STATUS_STYLES[d.status] ?? 'bg-slate-500/10 text-slate-400'">
                  {{ STATUS_LABELS[d.status] ?? d.status }}
                </span>
              </td>
              <td class="px-3 py-3 text-slate-400">{{ VISIBILITY_LABELS[d.visibility] }}</td>
              <td class="px-3 py-3 text-slate-400">{{ CLEARANCE_LABELS[d.clearance] }}</td>
              <td class="px-3 py-3 text-slate-400">{{ d.chunk_count }}</td>
              <td class="px-3 py-3 text-slate-500">{{ fmtTime(d.created_at) }}</td>
              <td class="whitespace-nowrap px-3 py-3 text-right">
                <button class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300" @click="previewDocId = d.id">
                  预览
                </button>
                <button class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300" @click="openChunks(d)">
                  分块
                </button>
                <button class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300" @click="openDocEditor(d)">
                  编辑
                </button>
                <button
                  v-if="d.status === 'ready' || d.status === 'failed'"
                  class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300"
                  @click="reprocess(d)"
                >
                  重新解析
                </button>
                <button
                  v-if="d.status === 'archived'"
                  class="mr-2 text-xs text-slate-500 transition hover:text-emerald-400"
                  @click="restore(d)"
                >
                  恢复
                </button>
                <button
                  v-else
                  class="mr-2 text-xs text-slate-500 transition hover:text-amber-400"
                  @click="archive(d)"
                >
                  归档
                </button>
                <button class="text-xs text-slate-500 transition hover:text-red-400" @click="remove(d)">
                  删除
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 文档编辑对话框 -->
    <teleport to="body">
      <div v-if="showDocEditor" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm" @click.self="showDocEditor = false">
        <div class="w-[420px] rounded-2xl bg-base-850 p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10">
          <h3 class="mb-5 text-base font-semibold text-slate-100">编辑文档</h3>
          <form class="flex flex-col gap-4" @submit.prevent="saveDoc">
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">标题</span>
              <input
                v-model="docForm.title"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60"
              />
            </label>
            <div class="grid grid-cols-2 gap-3">
              <label class="flex flex-col gap-1.5">
                <span class="text-sm text-slate-400">可见性</span>
                <select v-model="docForm.visibility" class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60">
                  <option value="public">空间内公开</option>
                  <option value="department">仅本部门</option>
                  <option value="owner">仅本人</option>
                </select>
              </label>
              <label class="flex flex-col gap-1.5">
                <span class="text-sm text-slate-400">密级</span>
                <select v-model="docForm.clearance" class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60">
                  <option value="public">公开</option>
                  <option value="internal">内部</option>
                  <option value="confidential">机密</option>
                </select>
              </label>
            </div>
            <div class="mt-1 flex justify-end gap-2">
              <button type="button" class="rounded-lg border border-white/10 px-4 py-2 text-sm text-slate-300 transition hover:bg-white/5" @click="showDocEditor = false">
                取消
              </button>
              <button
                type="submit"
                :disabled="savingDoc || !docForm.title"
                class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
              >
                {{ savingDoc ? '保存中…' : '保存' }}
              </button>
            </div>
          </form>
        </div>
      </div>

      <!-- 分块查看抽屉 -->
      <div v-if="chunksFor" class="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm" @click.self="chunksFor = null">
        <div class="flex h-full w-[560px] flex-col bg-base-850 shadow-2xl ring-1 ring-white/10">
          <div class="flex items-center justify-between border-b border-white/[0.06] px-5 py-4">
            <div>
              <h3 class="text-sm font-semibold text-slate-100">分块预览</h3>
              <p class="text-xs text-slate-500">{{ chunksFor.title }} · 共 {{ chunks.length }} 块</p>
            </div>
            <button class="text-slate-500 transition hover:text-slate-200" @click="chunksFor = null">✕</button>
          </div>
          <div class="min-h-0 flex-1 overflow-y-auto p-4">
            <div v-if="chunksLoading" class="py-10 text-center text-sm text-slate-500">加载中…</div>
            <div v-else-if="!chunks.length" class="py-10 text-center text-sm text-slate-600">没有分块</div>
            <div v-for="c in chunks" :key="c.id" class="mb-3 rounded-xl border border-white/10 bg-white/[0.03] p-3">
              <div class="mb-1.5 flex items-center gap-2 text-xs text-slate-500">
                <span class="rounded bg-white/10 px-1.5 py-0.5 font-medium text-slate-300">#{{ c.seq }}</span>
                <span class="truncate">{{ c.heading_path.join(' › ') }}</span>
                <span v-if="c.page_start" class="ml-auto">第 {{ c.page_start }} 页</span>
                <span>{{ c.char_count }} 字</span>
              </div>
              <p class="max-h-40 overflow-y-auto whitespace-pre-wrap text-xs leading-5 text-slate-400">{{ c.content }}</p>
            </div>
          </div>
        </div>
      </div>

      <!-- 成员管理对话框 -->
      <div v-if="membersFor" class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm" @click.self="membersFor = null">
        <div class="flex max-h-[80vh] w-[520px] flex-col rounded-2xl bg-base-850 p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10">
          <h3 class="mb-1 text-base font-semibold text-slate-100">成员管理 · {{ membersFor.name }}</h3>
          <p class="mb-4 text-xs text-slate-500">Owner 可管理空间与成员，Editor 可上传文档，Viewer 只读</p>

          <p v-if="memberError" class="mb-3 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-300">{{ memberError }}</p>

          <div class="mb-4 flex items-end gap-2">
            <label class="flex flex-1 flex-col gap-1">
              <span class="text-xs text-slate-400">按用户名添加成员</span>
              <input
                v-model="newMemberName"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60"
                placeholder="如 bob"
                @keydown.enter="lookupUser"
              />
            </label>
            <label class="flex flex-col gap-1">
              <span class="text-xs text-slate-400">角色</span>
              <select v-model="newMemberRole" class="rounded-lg border border-white/10 bg-white/5 px-2 py-2 text-sm text-slate-100 outline-none">
                <option value="viewer">Viewer</option>
                <option value="editor">Editor</option>
                <option value="owner">Owner</option>
              </select>
            </label>
            <button
              class="rounded-lg border border-cyan-400/30 bg-cyan-400/10 px-3 py-2 text-sm text-cyan-300 transition hover:bg-cyan-400/20 disabled:opacity-40"
              :disabled="!newMemberName.trim() || memberSaving"
              @click="lookupUser"
            >
              查找
            </button>
          </div>

          <div v-if="foundUser" class="mb-4 flex items-center justify-between rounded-lg bg-cyan-400/10 px-3 py-2 text-sm ring-1 ring-cyan-400/20">
            <span class="text-slate-200">
              {{ foundUser.display_name }} <span class="text-slate-500">（{{ foundUser.username }}）</span>
            </span>
            <button class="text-sm font-medium text-cyan-300 transition hover:text-cyan-200" :disabled="memberSaving" @click="addMember">
              {{ memberSaving ? '添加中…' : '加入空间' }}
            </button>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto">
            <div v-if="membersLoading" class="py-6 text-center text-sm text-slate-500">加载中…</div>
            <div
              v-for="m in members"
              :key="m.user_id"
              class="mb-1 flex items-center justify-between rounded-xl px-3 py-2 transition hover:bg-white/5"
            >
              <div>
                <span class="text-sm font-medium text-slate-200">{{ m.display_name }}</span>
                <span class="ml-2 text-xs text-slate-500">{{ m.username }}</span>
              </div>
              <div class="flex items-center gap-2">
                <select
                  :value="m.role"
                  class="rounded-lg border border-white/10 bg-white/5 px-2 py-1 text-xs text-slate-200 outline-none"
                  @change="changeRole(m, ($event.target as HTMLSelectElement).value as SpaceMember['role'])"
                >
                  <option value="owner">Owner</option>
                  <option value="editor">Editor</option>
                  <option value="viewer">Viewer</option>
                </select>
                <button class="text-xs text-slate-500 transition hover:text-red-400" @click="removeMember(m)">
                  移除
                </button>
              </div>
            </div>
          </div>

          <div class="mt-3 flex justify-end">
            <button class="rounded-lg border border-white/10 px-4 py-2 text-sm text-slate-300 transition hover:bg-white/5" @click="membersFor = null">
              关闭
            </button>
          </div>
        </div>
      </div>

      <!-- 新建 / 编辑空间对话框 -->
      <div
        v-if="showSpaceEditor"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
        @click.self="showSpaceEditor = false"
      >
        <div class="w-[420px] rounded-2xl bg-base-850 p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10">
          <h3 class="mb-5 text-base font-semibold text-slate-100">
            {{ editingSpace ? `编辑空间「${editingSpace.name}」` : '新建知识空间' }}
          </h3>
          <form class="flex flex-col gap-4" @submit.prevent="saveSpace">
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">名称</span>
              <input
                v-model="spaceForm.name"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60"
                placeholder="如 客服话术库"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">标识 slug（小写字母、数字、连字符）</span>
              <input
                v-model="spaceForm.slug"
                :disabled="!!editingSpace"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60 disabled:bg-white/[0.02] disabled:text-slate-600"
                placeholder="自动生成，如 kefu-scripts"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">描述</span>
              <textarea
                v-model="spaceForm.description"
                rows="2"
                class="resize-none rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60"
                placeholder="这个空间放什么资料"
              />
            </label>
            <label class="flex items-center gap-2 text-sm text-slate-300">
              <input v-model="spaceForm.is_public" type="checkbox" class="h-4 w-4 accent-cyan-500" />
              空间内公开（勾选后全员可见；不勾则按成员/部门/密级控制）
            </label>
            <p v-if="spaceError" class="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-300">
              {{ spaceError }}
            </p>
            <div class="mt-1 flex justify-end gap-2">
              <button
                type="button"
                class="rounded-lg border border-white/10 px-4 py-2 text-sm text-slate-300 transition hover:bg-white/5"
                @click="showSpaceEditor = false"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="savingSpace || !spaceForm.name || (!editingSpace && !spaceForm.slug)"
                class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
              >
                {{ savingSpace ? '保存中…' : '保存' }}
              </button>
            </div>
          </form>
        </div>
      </div>

      <!-- 文档原文预览 -->
      <DocumentPreviewModal :document-id="previewDocId" @close="previewDocId = null" />
    </teleport>
  </div>
</template>
