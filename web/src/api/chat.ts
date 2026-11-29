import { getToken, request } from './client'
import type { ChatEvent, ChatSession, ChatTurn } from '@/types'

export async function listSessions(): Promise<ChatSession[]> {
  return request<ChatSession[]>('/chat/sessions')
}

export async function createSession(spaceIds: string[], title?: string): Promise<ChatSession> {
  return request<ChatSession>('/chat/sessions', {
    method: 'POST',
    json: { space_ids: spaceIds, title: title ?? null },
  })
}

export async function deleteSession(sessionId: string): Promise<void> {
  return request<void>(`/chat/sessions/${sessionId}`, { method: 'DELETE' })
}

export async function renameSession(sessionId: string, title: string): Promise<ChatSession> {
  return request<ChatSession>(`/chat/sessions/${sessionId}`, { method: 'PATCH', json: { title } })
}

export async function listTurns(sessionId: string): Promise<ChatTurn[]> {
  return request<ChatTurn[]>(`/chat/sessions/${sessionId}/turns`)
}

export interface StreamHandlers {
  onEvent: (event: ChatEvent) => void
  signal?: AbortSignal
}

/** POST + ReadableStream 手动解析 SSE（浏览器 EventSource 不支持 POST）。 */
export async function sendMessage(
  sessionId: string,
  content: string,
  handlers: StreamHandlers,
): Promise<void> {
  const resp = await fetch(`/api/v1/chat/sessions/${sessionId}/messages`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}),
    },
    body: JSON.stringify({ content }),
    signal: handlers.signal,
  })
  if (!resp.ok || !resp.body) {
    const detail = await resp.json().catch(() => null)
    const message =
      typeof detail?.detail === 'string'
        ? detail.detail
        : (detail?.detail?.[0]?.msg ?? `发送失败（${resp.status}）`)
    throw new Error(message)
  }

  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  const dispatch = (block: string) => {
    const lines = block.split('\n')
    const eventName = lines
      .filter((l) => l.startsWith('event:'))
      .map((l) => l.slice(6).trim())
      .at(-1)
    const dataLines = lines
      .filter((l) => l.startsWith('data:'))
      .map((l) => l.slice(5).trimStart())
    if (!eventName || dataLines.length === 0) return
    try {
      handlers.onEvent({
        event: eventName,
        data: JSON.parse(dataLines.join('\n')),
      } as ChatEvent)
    } catch {
      // 残缺块忽略
    }
  }

  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    // SSE 以空行分隔事件块
    let sep: number
    while ((sep = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      dispatch(block)
    }
  }
  if (buffer.trim()) dispatch(buffer)
}
