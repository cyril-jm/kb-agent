# 多阶段构建：node 阶段构建前端，builder 用 uv 装依赖，runtime 只带虚拟环境与产物。
# 镜像包含 docling/torch 依赖，体积在 GB 级；如需缩小可把解析依赖拆进 worker 专用阶段。
FROM node:22-slim AS frontend

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# vue-tsc 类型检查并入 build；产物在 /web/dist
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
WORKDIR /app

# 先装依赖再拷代码：pyproject/uv.lock 不变时命中层缓存
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY . .
RUN uv sync --frozen --no-dev

FROM python:3.12-slim-bookworm

# libgomp1 是 torch / onnxruntime 的运行时依赖
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home appuser
WORKDIR /app
COPY --from=builder --chown=appuser:appuser /app /app
# 前端产物：FastAPI 托管为 SPA
COPY --from=frontend --chown=appuser:appuser /web/dist /app/web/dist

# 原始文件目录，compose 里挂成共享卷；named volume 首次挂载会继承这里的属主。
# 必须在切换 USER 前用 root 执行：/app 目录本身归 root（WORKDIR 创建），
# appuser 无权在其下新建目录。
RUN mkdir -p /app/data/raw && chown -R appuser:appuser /app/data

ENV PATH="/app/.venv/bin:$PATH"
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
