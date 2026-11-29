/** 后端 API 的类型定义，字段与 app/schemas 对齐。 */

export interface CurrentUser {
  id: string
  username: string
  display_name: string
  department: { id: string; code: string; name: string } | null
  max_clearance: 'public' | 'internal' | 'confidential'
  is_superuser: boolean
  space_roles: { space_id: string; role: string }[]
}

export interface Space {
  id: string
  slug: string
  name: string
  description: string
  is_public: boolean
  requires_review: boolean
}

export type DocStatus =
  | 'pending'
  | 'queued'
  | 'parsing'
  | 'chunking'
  | 'embedding'
  | 'ready'
  | 'failed'
  | 'archived'
  | 'awaiting_review'
  | 'rejected'

export interface DocumentItem {
  id: string
  space_id: string
  title: string
  file_name: string
  mime_type: string
  status: DocStatus
  status_error: string | null
  visibility: 'public' | 'department' | 'owner'
  department_ids: string[]
  clearance: 'public' | 'internal' | 'confidential'
  page_count: number | null
  chunk_count: number
  size_bytes: number
  created_at: string
  updated_at: string
  archived_at: string | null
}

export interface ChunkItem {
  id: string
  document_id: string
  seq: number
  content: string
  content_type: string
  heading_path: string[]
  page_start: number | null
  page_end: number | null
  char_count: number
}

export interface SpaceMember {
  user_id: string
  username: string
  display_name: string
  role: 'owner' | 'editor' | 'viewer'
}

export interface DocumentPage {
  items: DocumentItem[]
  next_cursor: string | null
}

export interface IngestJob {
  id: string
  document_id: string
  status: string
  attempts: number
  error_message: string | null
}

export interface ChatSession {
  id: string
  title: string | null
  space_ids: string[]
  created_at: string
  last_message_at: string
}

export interface Citation {
  index: number
  chunk_id: string
  document_id: string
  title: string
  file_name: string
  heading_path: string[]
  page_start: number | null
  page_end: number | null
  snippet?: string
}

export interface ChatTurn {
  id: string
  session_id: string
  user_message: string
  assistant_message: string
  intent: string
  finish_reason: string
  retrieval_rounds: number
  search_queries: string[]
  citations: Citation[]
  degraded: string[]
  latency_ms: number | null
  feedback: string | null
  created_at: string
}

export type ChatEvent =
  | { event: 'meta'; data: { turn_id: string; session_id: string; trace_id: string } }
  | { event: 'status'; data: { type: string; stage: string; round?: number } }
  | { event: 'analysis'; data: { type: string; intent: string; standalone_question: string } }
  | {
      event: 'retrieval'
      data: {
        type: string
        round: number
        hits: {
          index: number
          chunk_id: string
          document_id: string
          title: string
          file_name: string
          heading_path: string[]
          page_start: number | null
          page_end: number | null
          score: number
        }[]
        degraded: string[]
      }
    }
  | { event: 'grade'; data: { type: string; round: number; sufficient: boolean; reason: string } }
  | { event: 'token'; data: { type: string; text: string } }
  | {
      event: 'done'
      data: {
        turn_id: string
        finish_reason: string
        answer: string
        citations: Citation[]
      }
    }
  | { event: 'error'; data: { message: string } }

/** 管理员视图的用户。 */
export interface AdminUser {
  id: string
  username: string
  display_name: string
  email: string | null
  department_id: string | null
  department_name: string | null
  is_superuser: boolean
  is_active: boolean
  max_clearance: 'public' | 'internal' | 'confidential'
  created_at: string
}

export interface Department {
  id: string
  code: string
  name: string
  parent_id: string | null
  // 物化路径（祖先与自身 id 依次以 / 连接），用于层级展示与子树过滤
  path: string
  created_at: string
}

export interface AuditLogEntry {
  id: number
  created_at: string
  actor_username: string | null
  action: string
  resource_type: string
  resource_id: string
  detail: Record<string, unknown>
  ip: string | null
}
