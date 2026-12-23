"""Alembic 环境配置。

表结构以 SQLAlchemy 模型为唯一来源：
- 初始化迁移 0001 直接按模型建表；
- 后续新增字段/表用 `alembic revision --autogenerate -m "说明"` 生成增量迁移。

常用命令（在 backend 目录执行）：
    alembic upgrade head                 # 升到最新
    alembic revision --autogenerate -m "add xxx"
    alembic downgrade -1                 # 回退一步
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.db.session import Base
from app.models import *  # noqa: F401,F403  必须导入全部模型，autogenerate 才能识别

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连库。"""
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连库执行迁移。

    compare_type=True 让 autogenerate 能识别字段类型变更（例如 Numeric 精度调整），
    否则这类变更不会被写入迁移脚本，本地与生产会出现“代码以为改了、库没改”的偏差。
    NullPool 避免迁移连接被复用占用（迁移是短生命周期操作，不值得保留连接池）。
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
