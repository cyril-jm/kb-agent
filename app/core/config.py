"""集中管理所有可调参数；嵌套配置通过 `组__键` 形式的环境变量覆盖。"""

from functools import lru_cache

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseModel):
    name: str = "kb-agent"
    # 本地开发给了占位默认值，部署时必须通过环境变量覆盖
    secret_key: str = "dev-only-secret-change-me"
    access_token_expire_minutes: int = 120
    docs_enabled: bool = True
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3001"]
    )


class DatabaseSettings(BaseModel):
    # Langfuse 自托管占用本机 5432，本项目固定使用 5433
    url: str = "postgresql+psycopg://kb_agent:kb_agent@localhost:5433/kb_agent"
    pool_size: int = 5
    max_overflow: int = 10


class StorageSettings(BaseModel):
    raw_dir: str = "./data/raw"
    max_upload_mb: int = 50


class IngestSettings(BaseModel):
    worker_concurrency: int = 2
    poll_interval_s: float = 2.0
    max_attempts: int = 3
    max_pages: int = 500
    max_chunks: int = 3000
    stale_seconds: int = 600
    # PDF 解析器：docling（默认）/ mineru（走 MinerU API 的网络解析）
    pdf_parser: str = "docling"


class MinerUSettings(BaseModel):
    # MinerU API v4（https://mineru.net）的网络解析；token 在 mineru.net/apiManage 创建。
    # api_base_url 也可以指向自部署的兼容服务或代理。
    api_base_url: str = "https://mineru.net"
    api_token: str = ""
    # 模型版本：pipeline（常规 CPU 管线，速度快）/ vlm（视觉模型，对扫描件与复杂版面更好）
    model_version: str = "vlm"
    # 解析语言（OCR 与识别提示），ISO 639-1 码
    language: str = "ch"
    # 单次解析的整体上限（提交 + 轮询 + 下载），轮询间隔另计
    timeout_s: float = 600.0
    poll_interval_s: float = 5.0


class ChunkingSettings(BaseModel):
    max_chars: int = 700
    min_chars: int = 120
    overlap_chars: int = 100


class LLMSettings(BaseModel):
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str = ""
    model: str = "qwen-plus"
    # 意图路由等轻量调用使用的模型；留空沿用主模型
    light_model: str = "qwen-turbo"
    temperature: float = 0.2


class EmbeddingSettings(BaseModel):
    provider: str = "openai_compatible"  # openai_compatible / local
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str = ""
    model: str = "text-embedding-v3"
    # 与建表时的 vector(1024) 一致；改动需要迁移
    dim: int = 1024
    batch_size: int = 16


class RetrievalSettings(BaseModel):
    top_k: int = 5
    vector_k: int = 30
    keyword_k: int = 30
    rrf_k: int = 60
    keyword_weight: float = 1.0
    rerank_candidates: int = 20
    rerank_min_score: float = 0.3
    ef_search: int = 100
    max_scan_tuples: int = 20000
    iterative_scan: bool = True


class RerankSettings(BaseModel):
    provider: str = "http"  # http / local / none
    # dashscope：阿里云原生 rerank 接口；cohere：Jina/Cohere/硅基流动风格的 /rerank
    api_style: str = "dashscope"
    base_url: str = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    api_key: str = ""
    model: str = "gte-rerank-v2"
    timeout_s: float = 10.0


class AgentSettings(BaseModel):
    turn_timeout_s: float = 60.0
    max_retrieval_rounds: int = 2
    recursion_limit: int = 12
    max_context_chars: int = 6000
    history_max_messages: int = 12
    max_queries: int = 3
    # 消融实验 B：关闭后切题评估不再裁剪候选
    grade_pruning_enabled: bool = True


class LangfuseSettings(BaseModel):
    # 留空则 SDK 自动变为空实现，追踪整体关闭
    public_key: str = ""
    secret_key: str = ""
    host: str = "http://localhost:3000"
    tracing_enabled: bool = True
    # trace 的 environment 属性：dev / eval / prod
    environment: str = "dev"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_nested_delimiter="__", env_file=".env", extra="ignore")

    app: AppSettings = Field(default_factory=AppSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    mineru: MinerUSettings = Field(default_factory=MinerUSettings)
    chunking: ChunkingSettings = Field(default_factory=ChunkingSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    retrieval: RetrievalSettings = Field(default_factory=RetrievalSettings)
    rerank: RerankSettings = Field(default_factory=RerankSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    langfuse: LangfuseSettings = Field(default_factory=LangfuseSettings)


@lru_cache
def get_settings() -> Settings:
    return Settings()
