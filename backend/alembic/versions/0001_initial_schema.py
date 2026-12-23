"""初始化表结构（与需求文档第八章一致）。

说明：
- 本迁移按 SQLAlchemy 模型建表，保证“模型即结构”的单一来源；
- 后续字段变更请用 `alembic revision --autogenerate` 生成增量迁移，不要改本文件；
- PostgreSQL 下的按月分区属于物理优化，接入生产库后单独用 DDL 迁移处理。

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-22
"""

from alembic import op

from app.db.session import Base
from app.models import *  # noqa: F401,F403  导入全部模型以注册元数据

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """创建全部表与索引。"""
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    """回退：删除全部表（仅用于开发环境）。"""
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
