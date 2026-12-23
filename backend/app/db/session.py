"""数据库会话与基类。

说明：
- 使用 SQLAlchemy 2.0 声明式基类，模型统一继承 Base。
- 默认连接 SQLite（本地开箱即用），生产通过 WD_DATABASE_URL 切 PostgreSQL。
- 每次请求一个 Session，请求结束自动关闭。
"""

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def _build_engine():
    """按数据库类型创建引擎。

    SQLite 需要关闭同线程检查，并确保 data 目录存在。

    check_same_thread=False 是 FastAPI 线程池下的必要条件：连接可能在不同工作线程里取用。
    PostgreSQL 分支加 pool_pre_ping，避免长连接被服务端回收后报 "server closed the connection"。
    引擎在模块导入时创建一次，因此修改 WD_DATABASE_URL 后必须重启进程才生效。
    """
    url = settings.database_url
    if url.startswith("sqlite"):
        db_path = url.replace("sqlite:///", "")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(
            url,
            echo=settings.database_echo,
            connect_args={"check_same_thread": False},
        )
    return create_engine(url, echo=settings.database_echo, pool_pre_ping=True)


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：提供数据库会话。

    只在 finally 里 close、不做 commit：本系统的读接口占绝大多数，写操作（审计、快照）
    在各自 service 内显式 commit，避免“读请求意外提交脏数据”。
    会话用完即关闭，连接回到连接池，不会跨请求复用同一个 Session。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
