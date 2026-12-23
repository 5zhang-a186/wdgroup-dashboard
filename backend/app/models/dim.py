"""维度表模型（dim schema 的等价实现）。

本地 SQLite 不支持 schema 切换，因此用表名前缀区分层级：
dim_ / fact_ / meta_ / app_。切到 PostgreSQL 时可通过 search_path 或改表空间再分层。
"""

from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class DimBrand(Base):
    """品牌维表。"""

    __tablename__ = "dim_brand"

    brand_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    brand_name: Mapped[str] = mapped_column(String(32), nullable=False)
    brand_name_en: Mapped[str] = mapped_column(String(32), default="")
    color: Mapped[str] = mapped_column(String(16), default="")  # 前端图表配色
    sort_no: Mapped[int] = mapped_column(Integer, default=0)


class DimRegion(Base):
    """区域维表。"""

    __tablename__ = "dim_region"

    region_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    region_name: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_no: Mapped[int] = mapped_column(Integer, default=0)


class DimStore(Base):
    """门店维表：全系统唯一门店主键来源。"""

    __tablename__ = "dim_store"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    store_name: Mapped[str] = mapped_column(String(64), nullable=False)
    brand_id: Mapped[str] = mapped_column(String(16), ForeignKey("dim_brand.brand_id"), index=True)
    region_id: Mapped[str] = mapped_column(String(16), ForeignKey("dim_region.region_id"), index=True)
    city: Mapped[str] = mapped_column(String(32), default="")
    open_date: Mapped[date | None] = mapped_column(Date)
    close_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open / closed
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    cost_coverage: Mapped[float] = mapped_column(Numeric(5, 4), default=1)  # 成本覆盖率，用于“待补”判定
    scale: Mapped[float] = mapped_column(Numeric(6, 3), default=1)         # 门店体量系数（演示数据用）
    src_code: Mapped[str | None] = mapped_column(String(32), unique=True)  # 源系统门店编码（内部 POS 编码，如 POS-S0101）
    # 商户中心（vip.canqihulian.com，思迅天店 SaaS）的 8 位店铺ID，如 40144820。
    # 用途：商户中心“收银汇总/商品销售排行/外卖佣金”等导出文件只有店铺ID、没有看板门店编号，
    # 对账或导入时靠它把外部文件落到 dim_store.store_id。
    # 约束：仅收录商户中心店铺管理页可见的门店；停用/禁用门店的ID被页面遮挡时置 NULL（唯一索引允许多个 NULL）。
    mch_store_id: Mapped[str | None] = mapped_column(String(16), unique=True)


class DimPlatform(Base):
    """外卖平台维表。"""

    __tablename__ = "dim_platform"

    platform_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    platform_name: Mapped[str] = mapped_column(String(32), nullable=False)
    commission_rate: Mapped[float] = mapped_column(Numeric(6, 4), default=0)   # 佣金率
    ship_fee_per_order: Mapped[float] = mapped_column(Numeric(8, 2), default=0)  # 商家承担配送费/单


class DimStorePlatform(Base):
    """门店-平台开通关系：判定“不适用”的依据。"""

    __tablename__ = "dim_store_platform"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    platform_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)


class DimItem(Base):
    """商品/套餐维表。"""

    __tablename__ = "dim_item"

    item_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    item_name: Mapped[str] = mapped_column(String(64), nullable=False)
    brand_id: Mapped[str] = mapped_column(String(16), index=True)
    item_type: Mapped[str] = mapped_column(String(16), default="dish")  # dish / set
    category: Mapped[str] = mapped_column(String(16), default="")       # 品类，如 前菜/主菜/套餐
    sub_category: Mapped[str] = mapped_column(String(16), default="")   # 拉蒂娜套餐档位等
    meal_period: Mapped[str] = mapped_column(String(8), default="")     # 午市/晚市，非套餐为空
    audience: Mapped[str] = mapped_column(String(8), default="")        # 成人/儿童
    price: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    status: Mapped[str] = mapped_column(String(16), default="on_sale")


class DimActivity(Base):
    """活动档期台账（市场部补录）。"""

    __tablename__ = "dim_activity"

    activity_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    activity_name: Mapped[str] = mapped_column(String(64), nullable=False)
    brand_id: Mapped[str] = mapped_column(String(16), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String(16), default="全渠道")
    platform_id: Mapped[str | None] = mapped_column(String(16))
    bearer: Mapped[str] = mapped_column(String(32), default="")      # 补贴承担方
    expected_uplift: Mapped[float] = mapped_column(Numeric(6, 4), default=0)


class BridgeKeyAccount(Base):
    """重点账户名单（业务上即“疑似黄牛/代购”会员），按月维护；页面统称“重点账户”，不在字段里体现“黄牛”字样。"""

    __tablename__ = "bridge_key_account"

    member_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)  # YYYY-MM
    store_id: Mapped[str] = mapped_column(String(16), index=True)
    brand_id: Mapped[str] = mapped_column(String(16), index=True)
