"""门店维表新增商户中心店铺ID（dim_store.mch_store_id）。

背景：商户中心（vip.canqihulian.com）导出的收银汇总、商品销售排行、外卖结算单只带
8 位店铺ID，不带看板门店编号（S+品牌2位+序号2位）；没有映射列时，这些文件无法落到
dim_store.store_id，只能靠人工对名称。新增独立列而不是复用 src_code，是因为 src_code 是
内部 POS 编码，两者来源不同、生命周期不同，混用会让“源系统编码”语义失真。

Revision ID: 0003_store_mch_id
Revises: 0002_import_batch
Create Date: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_store_mch_id"
down_revision = "0002_import_batch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """新增列与唯一索引（幂等：已存在则跳过，便于多环境重复执行）。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c["name"] for c in inspector.get_columns("dim_store")}
    if "mch_store_id" not in columns:
        op.add_column("dim_store", sa.Column("mch_store_id", sa.String(16), nullable=True))
    indexes = {i["name"] for i in inspector.get_indexes("dim_store")}
    # SQLite 允许多个 NULL 共存在唯一索引里：禁用门店拿不到店铺ID时统一存 NULL，不会互相冲突
    if "uq_dim_store_mch_store_id" not in indexes:
        op.create_index("uq_dim_store_mch_store_id", "dim_store", ["mch_store_id"], unique=True)


def downgrade() -> None:
    """回滚：删除唯一索引与列。"""
    op.drop_index("uq_dim_store_mch_store_id", table_name="dim_store")
    op.drop_column("dim_store", "mch_store_id")
