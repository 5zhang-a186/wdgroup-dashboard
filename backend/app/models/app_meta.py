"""应用与元数据模型：用户、角色、数据范围、审计、指标字典、质量结果。"""

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class AppRole(Base):
    """角色表。权限码见 app/core/permissions.py。"""

    __tablename__ = "app_role"

    role_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    role_name: Mapped[str] = mapped_column(String(32), nullable=False)
    # 是否可见成本/毛利/佣金等敏感列
    can_view_cost: Mapped[bool] = mapped_column(Boolean, default=False)
    # 是否可见重点会员脱敏明细
    can_view_member_detail: Mapped[bool] = mapped_column(Boolean, default=False)
    # 是否可导出明细（页面汇总导出不受此限制）
    can_export_detail: Mapped[bool] = mapped_column(Boolean, default=False)


class AppUser(Base):
    """用户表。"""

    __tablename__ = "app_user"

    user_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(32), default="")
    password_hash: Mapped[str] = mapped_column(String(160), nullable=False)
    role_id: Mapped[str] = mapped_column(String(24), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AppUserScope(Base):
    """数据范围（行级权限）。

    三个字段均为可选：为空表示不限制该层级。
    例：品牌负责人只填 brand_id；区域负责人填 region_id；店长填 store_id。
    """

    __tablename__ = "app_user_scope"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(24), index=True)
    brand_id: Mapped[str | None] = mapped_column(String(16))
    region_id: Mapped[str | None] = mapped_column(String(16))
    store_id: Mapped[str | None] = mapped_column(String(16))


class AppExportAudit(Base):
    """导出审计：谁、导了什么、多少行、是否含敏感列。"""

    __tablename__ = "app_export_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(24), index=True)
    export_type: Mapped[str] = mapped_column(String(32))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    scope_text: Mapped[str] = mapped_column(String(128), default="")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    column_list: Mapped[str] = mapped_column(Text, default="")
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    approval_no: Mapped[str] = mapped_column(String(32), default="")
    file_name: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AppImportBatch(Base):
    """人工导入批次：记录谁在什么时候、用什么模板、导入多少行、成功失败各多少。

    人工导入的数据与系统后台产生的数据在事实表里按“主键覆盖”合并：
    同一门店同一天同一指标，后导入（或后台 T+1）的行会覆盖旧行，
    因此每次导入必须留下批次痕迹，便于回答“这个数字是后台来的还是手工导入的”。
    """

    __tablename__ = "app_import_batch"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_no: Mapped[str] = mapped_column(String(32), unique=True)
    template_code: Mapped[str] = mapped_column(String(32), index=True)  # 见 import_service.TEMPLATES
    template_name: Mapped[str] = mapped_column(String(48), default="")
    file_name: Mapped[str] = mapped_column(String(160), default="")
    user_id: Mapped[str] = mapped_column(String(24), index=True)
    user_name: Mapped[str] = mapped_column(String(48), default="")
    status: Mapped[str] = mapped_column(String(16), default="success")  # success / partial / failed
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    success_rows: Mapped[int] = mapped_column(Integer, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, default=0)
    insert_rows: Mapped[int] = mapped_column(Integer, default=0)
    update_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_preview: Mapped[str] = mapped_column(Text, default="")  # 前若干条错误（JSON 数组）
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AppQueryAudit(Base):
    """查询与 AI 留痕。"""

    __tablename__ = "app_query_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(24), index=True)
    page: Mapped[str] = mapped_column(String(32), default="")
    action: Mapped[str] = mapped_column(String(16), default="query")  # query / ai
    question: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[str] = mapped_column(String(200), default="")
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MetaMetricDef(Base):
    """指标字典：系统内指标的唯一定义来源。"""

    __tablename__ = "meta_metric_def"

    metric_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    metric_name: Mapped[str] = mapped_column(String(48), nullable=False)
    formula: Mapped[str] = mapped_column(String(200), default="")
    numerator: Mapped[str] = mapped_column(String(64), default="")
    denominator: Mapped[str] = mapped_column(String(64), default="")
    unit: Mapped[str] = mapped_column(String(16), default="元")
    precision: Mapped[int] = mapped_column(Integer, default=2)
    grain: Mapped[str] = mapped_column(String(48), default="门店×日")
    source: Mapped[str] = mapped_column(String(96), default="")
    refresh: Mapped[str] = mapped_column(String(24), default="T+1")
    missing_rule: Mapped[str] = mapped_column(String(160), default="")
    status: Mapped[str] = mapped_column(String(24), default="confirmed")  # confirmed / pending_finance
    version: Mapped[str] = mapped_column(String(16), default="v1.0")


class MetaDataFreshness(Base):
    """数据新鲜度：按数据域记录最新业务日期与入仓时间。"""

    __tablename__ = "meta_data_freshness"

    data_domain: Mapped[str] = mapped_column(String(24), primary_key=True)
    domain_name: Mapped[str] = mapped_column(String(32), nullable=False)
    latest_biz_date: Mapped[date | None] = mapped_column(Date)
    etl_time: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(String(160), default="")


class MetaDqResult(Base):
    """数据质量校验结果。"""

    __tablename__ = "meta_dq_result"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_date: Mapped[date] = mapped_column(Date, index=True)
    rule_code: Mapped[str] = mapped_column(String(16))
    rule_name: Mapped[str] = mapped_column(String(96))
    passed: Mapped[bool] = mapped_column(Boolean, default=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MetaAnomaly(Base):
    """异常与状态清单：缺失、待补、拆分不一致等。"""

    __tablename__ = "meta_anomaly"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    biz_date: Mapped[date | None] = mapped_column(Date)
    store_id: Mapped[str] = mapped_column(String(16), index=True)
    anomaly_type: Mapped[str] = mapped_column(String(24))  # 缺失/待补/拆分不一致/闭店
    level: Mapped[str] = mapped_column(String(16), default="warn")  # err/warn/mismatch/closed
    detail: Mapped[str] = mapped_column(String(200), default="")


class MetaSnapshot(Base):
    """报表快照：月报/周报冻结口径，便于追溯。"""

    __tablename__ = "meta_snapshot"

    snapshot_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    report_type: Mapped[str] = mapped_column(String(16), default="monthly")
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    scope_text: Mapped[str] = mapped_column(String(128), default="")
    metric_version: Mapped[str] = mapped_column(String(16), default="v1.0")
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
