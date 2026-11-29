"""问答图的状态与运行期上下文。

GraphState 会被检查点持久化到 PostgreSQL；TurnContext 只在一次运行内有效，
不落库——权限范围是"这一次请求"的事实，用户下一轮可能已被收回权限。
"""

from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

from app.db.models.enums import FinishReason
from app.services.acl import AccessScope


class SearchHit(TypedDict):
    """检索候选：引用与上下文拼装都依赖这些字段。"""

    index: int
    chunk_id: str
    document_id: str
    title: str
    file_name: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    content: str


class GradeOutcome(TypedDict):
    sufficient: bool
    relevant_indexes: list[int]
    reason: str


class Citation(TypedDict):
    index: int
    chunk_id: str
    document_id: str
    title: str
    file_name: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None


class GraphState(TypedDict, total=False):
    # 本轮输入
    question: str
    # 对话历史，跨轮累积（add_messages 追加语义）
    messages: Annotated[list[BaseMessage], add_messages]
    # 中间产物（每轮开始时重置）
    intent: str  # kb_qa / chitchat
    standalone_question: str
    search_queries: list[str]
    retrieval_round: int
    candidates: list[SearchHit]
    grade: GradeOutcome | None
    degraded: list[str]
    fallbacks: list[str]
    prompt_tokens: int
    completion_tokens: int
    # 输出
    answer: str
    citations: list[Citation]
    finish_reason: str


class TurnContext(TypedDict):
    services: object  # Services 数据类，避免与 graph 包形成循环导入
    scope: AccessScope
    session_id: str
    turn_id: str
    trace_id: str
    # 本轮允许检索的空间（会话创建时选定 ∩ 当前可见范围）
    space_ids: list[str]


_FINISH_REASONS = {reason.value for reason in FinishReason}


def parse_finish_reason(value: object) -> str:
    text = str(value or "")
    return text if text in _FINISH_REASONS else "error"
