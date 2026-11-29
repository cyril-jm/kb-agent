"""v1 接口聚合路由。"""

from fastapi import APIRouter

from app.api.v1 import admin, auth, chat, documents, jobs, retrieval, spaces

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(spaces.router)
api_router.include_router(documents.router)
api_router.include_router(jobs.router)
api_router.include_router(retrieval.router)
api_router.include_router(chat.router)
api_router.include_router(admin.router)
