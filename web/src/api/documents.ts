import { request, requestBlob, upload } from './client'
import type { ChunkItem, DocumentItem, DocumentPage, IngestJob, Space, SpaceMember } from '@/types'

export async function listSpaces(): Promise<Space[]> {
  return request<Space[]>('/spaces')
}

export async function createSpace(payload: {
  slug: string
  name: string
  description?: string
  is_public?: boolean
}): Promise<Space> {
  return request<Space>('/spaces', { method: 'POST', json: payload })
}

export async function updateSpace(
  spaceId: string,
  payload: { name?: string; description?: string; is_public?: boolean },
): Promise<Space> {
  return request<Space>(`/spaces/${spaceId}`, { method: 'PATCH', json: payload })
}

export async function deleteSpace(spaceId: string): Promise<void> {
  return request<void>(`/spaces/${spaceId}`, { method: 'DELETE' })
}

export async function listDocuments(
  spaceId: string,
  limit = 50,
): Promise<DocumentPage> {
  return request<DocumentPage>(`/spaces/${spaceId}/documents?limit=${limit}`)
}

export async function uploadDocument(
  spaceId: string,
  file: File,
  visibility: 'public' | 'department' | 'owner' = 'public',
): Promise<{ document_id: string; job_id: string }> {
  const form = new FormData()
  form.append('file', file)
  form.append('visibility', visibility)
  return upload(`/spaces/${spaceId}/documents`, form)
}

export async function listArchived(spaceId: string, limit = 50): Promise<DocumentPage> {
  return request<DocumentPage>(`/spaces/${spaceId}/documents?limit=${limit}&status=archived`)
}

export async function getDocument(documentId: string): Promise<DocumentItem> {
  return request<DocumentItem>(`/documents/${documentId}`)
}

/** 拉取原始文件内容，用于在线预览或触发下载。 */
export async function fetchDocumentFile(documentId: string): Promise<Blob> {
  return requestBlob(`/documents/${documentId}/file`)
}

export async function deleteDocument(documentId: string): Promise<void> {
  return request<void>(`/documents/${documentId}`, { method: 'DELETE' })
}

export async function reprocessDocument(documentId: string): Promise<DocumentItem> {
  return request<DocumentItem>(`/documents/${documentId}/reprocess`, { method: 'POST' })
}

export async function getJob(jobId: string): Promise<IngestJob> {
  return request<IngestJob>(`/jobs/${jobId}`)
}

export async function updateDocument(
  documentId: string,
  payload: {
    title?: string
    visibility?: 'public' | 'department' | 'owner'
    clearance?: 'public' | 'internal' | 'confidential'
  },
): Promise<DocumentItem> {
  return request<DocumentItem>(`/documents/${documentId}`, { method: 'PATCH', json: payload })
}

export async function archiveDocument(documentId: string): Promise<DocumentItem> {
  return request<DocumentItem>(`/documents/${documentId}/archive`, { method: 'POST' })
}

export async function restoreDocument(documentId: string): Promise<DocumentItem> {
  return request<DocumentItem>(`/documents/${documentId}/restore`, { method: 'POST' })
}

export async function retryJob(jobId: string): Promise<IngestJob> {
  return request<IngestJob>(`/jobs/${jobId}/retry`, { method: 'POST' })
}

export async function listChunks(documentId: string): Promise<ChunkItem[]> {
  return request<ChunkItem[]>(`/documents/${documentId}/chunks`)
}

// ---- 空间成员 ----

export async function listMembers(spaceId: string): Promise<SpaceMember[]> {
  return request<SpaceMember[]>(`/spaces/${spaceId}/members`)
}

export async function lookupUser(
  spaceId: string,
  username: string,
): Promise<{ id: string; username: string; display_name: string }> {
  return request(
    `/spaces/${spaceId}/user-lookup?username=${encodeURIComponent(username)}`,
  )
}

export async function addMember(
  spaceId: string,
  userId: string,
  role: SpaceMember['role'],
): Promise<SpaceMember> {
  return request<SpaceMember>(`/spaces/${spaceId}/members`, {
    method: 'POST',
    json: { user_id: userId, role },
  })
}

export async function updateMemberRole(
  spaceId: string,
  userId: string,
  role: SpaceMember['role'],
): Promise<SpaceMember> {
  return request<SpaceMember>(`/spaces/${spaceId}/members/${userId}`, {
    method: 'PATCH',
    json: { role },
  })
}

export async function removeMember(spaceId: string, userId: string): Promise<void> {
  return request<void>(`/spaces/${spaceId}/members/${userId}`, { method: 'DELETE' })
}
