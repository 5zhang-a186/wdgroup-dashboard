"""应用入口。

启动：
    cd backend
    uvicorn app.main:app --reload --port 8000

文档：
    http://127.0.0.1:8000/docs
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.db.session import Base, engine
from app.models import *  # noqa: F401,F403  导入全部模型，确保建表完整


@asynccontextmanager
async def lifespan(app: FastAPI):
    """开发环境自动建表；生产环境用 Alembic 迁移，不在此处建表。"""
    if settings.env in ("dev", "test"):
        Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="四品牌全门店运营数据看板后端：指标聚合、明细、导出、AI 问数。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health() -> dict:
    """健康检查，供部署探针使用。"""
    return {"status": "ok", "env": settings.env, "version": "1.0.0"}


@app.get("/", tags=["system"])
def root() -> dict:
    """根路径给出接口入口提示。"""
    return {
        "name": settings.app_name,
        "docs": "/docs",
        "api": settings.api_prefix,
    }
