"""问答图节点的结构化输出模型。"""

from pydantic import BaseModel, Field


class QueryAnalysisModel(BaseModel):
    intent: str = Field(description="问题类型：kb_qa（知识库问答）或 chitchat（闲聊）")
    standalone_question: str = Field(description="结合对话历史消解指代后的独立问题")
    search_queries: list[str] = Field(
        min_length=1, max_length=3, description="检索知识库用的查询，改用文档里可能出现的说法"
    )


class GradeResultModel(BaseModel):
    sufficient: bool = Field(description="资料合起来是否足以回答问题")
    relevant_indexes: list[int] = Field(description="切题的资料编号，从 1 开始")
    reason: str = Field(description="判断理由；不足时说明缺什么")


class RewriteResultModel(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=3, description="与之前不同的检索词")
