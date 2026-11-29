<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import * as adminApi from '@/api/admin'
import type { AdminUser, AuditLogEntry, Department } from '@/types'

const tab = ref<'users' | 'departments' | 'audit'>('users')

const users = ref<AdminUser[]>([])
const departments = ref<Department[]>([])
const auditLogs = ref<AuditLogEntry[]>([])
const loading = ref(false)
const error = ref('')
const notice = ref('')

// 对话框状态：editing 为 null 表示新建
const showEditor = ref(false)
const editing = ref<AdminUser | null>(null)
const saving = ref(false)
const form = ref({
  username: '',
  password: '',
  display_name: '',
  email: '',
  department_id: '',
  is_superuser: false,
  max_clearance: 'internal' as 'public' | 'internal' | 'confidential',
})

// 部门对话框
const showDeptEditor = ref(false)
const editingDept = ref<Department | null>(null)
const deptForm = ref({ code: '', name: '', parent_id: '' })

// 父级选项：编辑时排除自身及子树（path 前缀判断）；服务端校验仍是权威
const deptParentOptions = computed<Department[]>(() => {
  const editing = editingDept.value
  if (!editing) return departments.value
  return departments.value.filter((d) => !d.path.startsWith(editing.path))
})

const CLEARANCE_LABELS: Record<string, string> = {
  public: '公开',
  internal: '内部',
  confidential: '机密',
}

const TABS = [
  { key: 'users', label: '账号管理' },
  { key: 'departments', label: '部门管理' },
  { key: 'audit', label: '审计日志' },
] as const

async function switchTab(key: 'users' | 'departments' | 'audit'): Promise<void> {
  tab.value = key
  await reload()
}

onMounted(reload)

async function reload(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    if (tab.value === 'users') {
      ;[users.value, departments.value] = await Promise.all([
        adminApi.listUsers(),
        adminApi.listDepartments(),
      ])
    } else if (tab.value === 'departments') {
      departments.value = await adminApi.listDepartments()
    } else {
      auditLogs.value = await adminApi.listAuditLogs()
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : '加载失败'
  } finally {
    loading.value = false
  }
}

// ---- 账号 ----
function openCreate(): void {
  editing.value = null
  form.value = {
    username: '',
    password: '',
    display_name: '',
    email: '',
    department_id: '',
    is_superuser: false,
    max_clearance: 'internal',
  }
  showEditor.value = true
}

function openEdit(user: AdminUser): void {
  editing.value = user
  form.value = {
    username: user.username,
    password: '',
    display_name: user.display_name,
    email: user.email ?? '',
    department_id: user.department_id ?? '',
    is_superuser: user.is_superuser,
    max_clearance: user.max_clearance,
  }
  showEditor.value = true
}

async function save(): Promise<void> {
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const departmentId = form.value.department_id || null
    if (editing.value) {
      const payload: Record<string, unknown> = {
        display_name: form.value.display_name,
        email: form.value.email || null,
        department_id: departmentId,
        is_superuser: form.value.is_superuser,
        max_clearance: form.value.max_clearance,
      }
      if (form.value.password) payload.password = form.value.password
      await adminApi.updateUser(editing.value.id, payload)
      notice.value = `已更新 ${form.value.display_name}`
    } else {
      await adminApi.createUser({
        username: form.value.username,
        password: form.value.password,
        display_name: form.value.display_name,
        email: form.value.email || null,
        department_id: departmentId,
        is_superuser: form.value.is_superuser,
        max_clearance: form.value.max_clearance,
      })
      notice.value = `已创建 ${form.value.display_name}（${form.value.is_superuser ? '管理员' : '成员'}）`
    }
    showEditor.value = false
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function toggleActive(user: AdminUser): Promise<void> {
  error.value = ''
  try {
    await adminApi.updateUser(user.id, { is_active: !user.is_active })
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '操作失败'
  }
}

async function remove(user: AdminUser): Promise<void> {
  if (!confirm(`删除账号「${user.display_name}（${user.username}）」？`)) return
  error.value = ''
  try {
    await adminApi.deleteUser(user.id)
    notice.value = `已删除 ${user.username}`
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '删除失败'
  }
}

// ---- 部门 ----
function openCreateDept(): void {
  editingDept.value = null
  deptForm.value = { code: '', name: '', parent_id: '' }
  showDeptEditor.value = true
}

function openEditDept(dept: Department): void {
  editingDept.value = dept
  deptForm.value = { code: dept.code, name: dept.name, parent_id: dept.parent_id ?? '' }
  showDeptEditor.value = true
}

async function saveDept(): Promise<void> {
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    if (editingDept.value) {
      await adminApi.updateDepartment(editingDept.value.id, {
        name: deptForm.value.name,
        parent_id: deptForm.value.parent_id || null,
      })
      notice.value = `已更新部门 ${deptForm.value.name}`
    } else {
      await adminApi.createDepartment({
        code: deptForm.value.code,
        name: deptForm.value.name,
        parent_id: deptForm.value.parent_id || null,
      })
      notice.value = `已创建部门 ${deptForm.value.name}`
    }
    showDeptEditor.value = false
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function removeDept(dept: Department): Promise<void> {
  if (!confirm(`删除部门「${dept.name}」？`)) return
  error.value = ''
  try {
    await adminApi.deleteDepartment(dept.id)
    notice.value = `已删除部门 ${dept.name}`
    await reload()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '删除失败'
  }
}

function fmtTime(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', {
    dateStyle: 'short',
    timeStyle: 'medium',
  })
}

function fmtDate(iso: string): string {
  return new Date(iso).toLocaleDateString('zh-CN')
}
</script>

<template>
  <div class="flex h-full flex-col bg-base-950">
    <div class="flex items-center gap-6 border-b border-white/[0.06] bg-base-900 px-6">
      <div class="flex gap-1 py-3">
        <button
          v-for="t in TABS"
          :key="t.key"
          class="rounded-lg px-4 py-2 text-sm transition"
          :class="
            tab === t.key
              ? 'bg-cyan-400/10 font-medium text-cyan-300 ring-1 ring-cyan-400/20'
              : 'text-slate-400 hover:bg-white/5'
          "
          @click="switchTab(t.key)"
        >
          {{ t.label }}
        </button>
      </div>
      <button
        v-if="tab === 'users'"
        class="ml-auto rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110"
        @click="openCreate"
      >
        新建账号
      </button>
      <button
        v-else-if="tab === 'departments'"
        class="ml-auto rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110"
        @click="openCreateDept"
      >
        新建部门
      </button>
    </div>

    <p v-if="error" class="mx-6 mt-3 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-300">
      {{ error }}
    </p>
    <p v-if="notice" class="mx-6 mt-3 rounded-lg bg-emerald-500/10 px-3 py-2 text-sm text-emerald-300">
      {{ notice }}
    </p>

    <div class="min-h-0 flex-1 overflow-y-auto p-6">
      <div v-if="loading" class="py-10 text-center text-sm text-slate-500">加载中…</div>

      <!-- 账号管理 -->
      <table v-else-if="tab === 'users'" class="w-full text-sm">
        <thead>
          <tr class="text-left text-xs text-slate-500">
            <th class="px-3 py-2 font-medium">账号</th>
            <th class="px-3 py-2 font-medium">部门</th>
            <th class="px-3 py-2 font-medium">角色</th>
            <th class="px-3 py-2 font-medium">最高密级</th>
            <th class="px-3 py-2 font-medium">状态</th>
            <th class="px-3 py-2 font-medium">创建时间</th>
            <th class="px-3 py-2 text-right font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="u in users"
            :key="u.id"
            class="border-t border-white/[0.06] transition hover:bg-white/[0.03]"
          >
            <td class="px-3 py-3">
              <div class="font-medium text-slate-200">{{ u.display_name }}</div>
              <div class="text-xs text-slate-500">{{ u.username }}</div>
            </td>
            <td class="px-3 py-3 text-slate-400">{{ u.department_name ?? '—' }}</td>
            <td class="px-3 py-3">
              <span
                class="rounded-full px-2 py-0.5 text-xs"
                :class="u.is_superuser ? 'bg-amber-400/10 text-amber-300' : 'bg-white/10 text-slate-400'"
              >
                {{ u.is_superuser ? '管理员' : '成员' }}
              </span>
            </td>
            <td class="px-3 py-3 text-slate-400">{{ CLEARANCE_LABELS[u.max_clearance] }}</td>
            <td class="px-3 py-3">
              <span
                class="rounded-full px-2 py-0.5 text-xs"
                :class="u.is_active ? 'bg-emerald-500/10 text-emerald-300' : 'bg-white/10 text-slate-500'"
              >
                {{ u.is_active ? '启用' : '停用' }}
              </span>
            </td>
            <td class="px-3 py-3 text-slate-500">{{ fmtDate(u.created_at) }}</td>
            <td class="px-3 py-3 text-right">
              <button
                class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300"
                @click="openEdit(u)"
              >
                编辑
              </button>
              <button
                v-if="u.is_active"
                class="mr-2 text-xs text-slate-500 transition hover:text-amber-400"
                @click="toggleActive(u)"
              >
                停用
              </button>
              <button
                v-else
                class="mr-2 text-xs text-slate-500 transition hover:text-emerald-400"
                @click="toggleActive(u)"
              >
                启用
              </button>
              <button
                class="text-xs text-slate-500 transition hover:text-red-400"
                @click="remove(u)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 部门管理 -->
      <table v-else-if="tab === 'departments'" class="w-full text-sm">
        <thead>
          <tr class="text-left text-xs text-slate-500">
            <th class="px-3 py-2 font-medium">部门</th>
            <th class="px-3 py-2 font-medium">编码</th>
            <th class="px-3 py-2 font-medium">上级部门</th>
            <th class="px-3 py-2 font-medium">创建时间</th>
            <th class="px-3 py-2 text-right font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="d in departments"
            :key="d.id"
            class="border-t border-white/[0.06] transition hover:bg-white/[0.03]"
          >
            <td class="px-3 py-3 font-medium text-slate-200">{{ d.name }}</td>
            <td class="px-3 py-3 text-slate-400">{{ d.code }}</td>
            <td class="px-3 py-3 text-slate-400">
              {{ departments.find((p) => p.id === d.parent_id)?.name ?? '—' }}
            </td>
            <td class="px-3 py-3 text-slate-500">{{ fmtDate(d.created_at) }}</td>
            <td class="px-3 py-3 text-right">
              <button
                class="mr-2 text-xs text-slate-500 transition hover:text-cyan-300"
                @click="openEditDept(d)"
              >
                改名
              </button>
              <button
                class="text-xs text-slate-500 transition hover:text-red-400"
                @click="removeDept(d)"
              >
                删除
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 审计日志 -->
      <table v-else class="w-full text-sm">
        <thead>
          <tr class="text-left text-xs text-slate-500">
            <th class="px-3 py-2 font-medium">时间</th>
            <th class="px-3 py-2 font-medium">操作人</th>
            <th class="px-3 py-2 font-medium">动作</th>
            <th class="px-3 py-2 font-medium">对象</th>
            <th class="px-3 py-2 font-medium">详情</th>
            <th class="px-3 py-2 font-medium">IP</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="log in auditLogs"
            :key="log.id"
            class="border-t border-white/[0.06] align-top transition hover:bg-white/[0.03]"
          >
            <td class="whitespace-nowrap px-3 py-2.5 text-slate-400">{{ fmtTime(log.created_at) }}</td>
            <td class="px-3 py-2.5 text-slate-300">{{ log.actor_username ?? '—' }}</td>
            <td class="px-3 py-2.5">
              <span class="rounded bg-white/10 px-1.5 py-0.5 font-mono text-xs text-slate-300">{{
                log.action
              }}</span>
            </td>
            <td class="px-3 py-2.5 text-xs text-slate-400">
              {{ log.resource_type }}<br /><span class="text-slate-600">{{
                log.resource_id.slice(0, 8)
              }}</span>
            </td>
            <td class="max-w-[320px] px-3 py-2.5">
              <code class="block break-all text-xs text-slate-500">{{
                JSON.stringify(log.detail)
              }}</code>
            </td>
            <td class="px-3 py-2.5 text-xs text-slate-500">{{ log.ip ?? '—' }}</td>
          </tr>
          <tr v-if="!auditLogs.length">
            <td colspan="6" class="py-10 text-center text-sm text-slate-600">暂无审计记录</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 账号对话框 -->
    <teleport to="body">
      <div
        v-if="showEditor"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
        @click.self="showEditor = false"
      >
        <div class="w-[420px] rounded-2xl bg-base-850 p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10">
          <h3 class="mb-5 text-base font-semibold text-slate-100">
            {{ editing ? `编辑 ${editing.display_name}` : '新建账号' }}
          </h3>
          <form class="flex flex-col gap-4" @submit.prevent="save">
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">用户名</span>
              <input
                v-model="form.username"
                :disabled="!!editing"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60 disabled:bg-white/[0.02] disabled:text-slate-600"
                placeholder="登录用，字母数字"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">
                {{ editing ? '重置密码（留空不改）' : '初始密码' }}
              </span>
              <input
                v-model="form.password"
                type="password"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60"
                :placeholder="editing ? '留空保持原密码' : '至少 8 位'"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">姓名</span>
              <input
                v-model="form.display_name"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60"
              />
            </label>
            <div class="grid grid-cols-2 gap-3">
              <label class="flex flex-col gap-1.5">
                <span class="text-sm text-slate-400">部门</span>
                <select
                  v-model="form.department_id"
                  class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60"
                >
                  <option value="">未分配</option>
                  <option v-for="d in departments" :key="d.id" :value="d.id">
                    {{ d.name }}
                  </option>
                </select>
              </label>
              <label class="flex flex-col gap-1.5">
                <span class="text-sm text-slate-400">最高密级</span>
                <select
                  v-model="form.max_clearance"
                  class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60"
                >
                  <option value="public">公开</option>
                  <option value="internal">内部</option>
                  <option value="confidential">机密</option>
                </select>
              </label>
            </div>
            <label class="flex items-center gap-2 text-sm text-slate-300">
              <input v-model="form.is_superuser" type="checkbox" class="h-4 w-4 accent-cyan-500" />
              管理员角色（可进入账号管理）
            </label>
            <div class="mt-2 flex justify-end gap-2">
              <button
                type="button"
                class="rounded-lg border border-white/10 px-4 py-2 text-sm text-slate-300 transition hover:bg-white/5"
                @click="showEditor = false"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="saving"
                class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
              >
                {{ saving ? '保存中…' : '保存' }}
              </button>
            </div>
          </form>
        </div>
      </div>

      <!-- 部门对话框 -->
      <div
        v-if="showDeptEditor"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
        @click.self="showDeptEditor = false"
      >
        <div class="w-[420px] rounded-2xl bg-base-850 p-6 shadow-2xl shadow-black/60 ring-1 ring-white/10">
          <h3 class="mb-5 text-base font-semibold text-slate-100">
            {{ editingDept ? `编辑部门「${editingDept.name}」` : '新建部门' }}
          </h3>
          <form class="flex flex-col gap-4" @submit.prevent="saveDept">
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">编码（小写字母数字，创建后不可改）</span>
              <input
                v-model="deptForm.code"
                :disabled="!!editingDept"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60 disabled:bg-white/[0.02] disabled:text-slate-600"
                placeholder="如 sales"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">名称</span>
              <input
                v-model="deptForm.name"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 outline-none focus:border-cyan-400/60"
                placeholder="如 销售部"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-sm text-slate-400">上级部门（可选）</span>
              <select
                v-model="deptForm.parent_id"
                class="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 outline-none focus:border-cyan-400/60"
              >
                <option value="">无（作为根部门）</option>
                <option v-for="d in deptParentOptions" :key="d.id" :value="d.id">
                  {{ d.name }}
                </option>
              </select>
            </label>
            <div class="mt-1 flex justify-end gap-2">
              <button
                type="button"
                class="rounded-lg border border-white/10 px-4 py-2 text-sm text-slate-300 transition hover:bg-white/5"
                @click="showDeptEditor = false"
              >
                取消
              </button>
              <button
                type="submit"
                :disabled="saving || !deptForm.name || (!editingDept && !deptForm.code)"
                class="rounded-lg bg-gradient-to-r from-cyan-500 to-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:brightness-110 disabled:opacity-50"
              >
                {{ saving ? '保存中…' : '保存' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </teleport>
  </div>
</template>
