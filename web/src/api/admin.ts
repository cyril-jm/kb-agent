import { request } from './client'
import type { AdminUser, AuditLogEntry, Department } from '@/types'

export async function listUsers(): Promise<AdminUser[]> {
  return request<AdminUser[]>('/admin/users')
}

export async function createUser(payload: {
  username: string
  password: string
  display_name: string
  email?: string | null
  department_id?: string | null
  is_superuser: boolean
  max_clearance: 'public' | 'internal' | 'confidential'
}): Promise<AdminUser> {
  return request<AdminUser>('/admin/users', { method: 'POST', json: payload })
}

export async function updateUser(
  userId: string,
  payload: {
    display_name?: string
    email?: string | null
    department_id?: string | null
    is_superuser?: boolean
    is_active?: boolean
    max_clearance?: 'public' | 'internal' | 'confidential'
    password?: string
  },
): Promise<AdminUser> {
  return request<AdminUser>(`/admin/users/${userId}`, { method: 'PATCH', json: payload })
}

export async function deleteUser(userId: string): Promise<void> {
  return request<void>(`/admin/users/${userId}`, { method: 'DELETE' })
}

export async function listDepartments(): Promise<Department[]> {
  return request<Department[]>('/admin/departments')
}

export async function createDepartment(payload: {
  code: string
  name: string
  parent_id?: string | null
}): Promise<Department> {
  return request<Department>('/admin/departments', { method: 'POST', json: payload })
}

export async function updateDepartment(
  deptId: string,
  payload: { name?: string; parent_id?: string | null },
): Promise<Department> {
  return request<Department>(`/admin/departments/${deptId}`, { method: 'PATCH', json: payload })
}

export async function deleteDepartment(deptId: string): Promise<void> {
  return request<void>(`/admin/departments/${deptId}`, { method: 'DELETE' })
}

export async function listAuditLogs(limit = 100): Promise<AuditLogEntry[]> {
  return request<AuditLogEntry[]>(`/admin/audit-logs?limit=${limit}`)
}
