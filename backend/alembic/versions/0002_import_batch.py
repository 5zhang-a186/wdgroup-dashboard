"""新增人工导入批次表 app_import_batch。

背景：项目数据一部分来自系统后台（营业/外卖等），一部分需要人工导入（预算、成本、结算等），
两者在事实表中按主键覆盖合并。为了能回答“这个数字是后台来的还是手工导的”，
每次导入记录一批，包含模板、文件、操作人、成功/失败行数与前若干条错误。

Revision ID: 0002_import_batch
Revises: 0001_initial_schema
Create Date: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_import_batch"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """创建导入批次表（幂等：已存在则跳过，便于本地 SQLite 直接建表后补迁移）。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "app_import_batch" in inspector.get_table_names():
        return
    op.create_table(
        "app_import_batch",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("batch_no", sa.String(32), nullable=False, unique=True),
        sa.Column("template_code", sa.String(32), nullable=False),
        sa.Column("template_name", sa.String(48), nullable=False, server_default=""),
        sa.Column("file_name", sa.String(160), nullable=False, server_default=""),
        sa.Column("user_id", sa.String(24), nullable=False),
        sa.Column("user_name", sa.String(48), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="success"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("success_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("insert_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("update_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_preview", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_app_import_batch_template_code", "app_import_batch", ["template_code"])
    op.create_index("ix_app_import_batch_user_id", "app_import_batch", ["user_id"])


def downgrade() -> None:
    """回滚：删除导入批次表。"""
    op.drop_table("app_import_batch")
