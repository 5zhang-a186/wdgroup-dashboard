"""事实表模型。

粒度约定见需求文档第八章；所有事实表同时保留业务日期与入仓批次，
便于回补与“数据更新时间”展示。
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class FactSalesDaily(Base):
    """门店营业日事实：流水、优惠、实收、客流、订单数。"""

    __tablename__ = "fact_sales_daily"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    gross_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    discount_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    net_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    guest_count: Mapped[int] = mapped_column(Integer, default=0)
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    data_status: Mapped[str] = mapped_column(String(16), default="ok")  # ok / missing
    etl_batch_id: Mapped[str | None] = mapped_column(String(32))


class FactDiscountDaily(Base):
    """优惠按分类的日汇总。

    源系统为单据×优惠行明细，这里落“门店×日×优惠分类”的汇总，
    满足折扣结构分析；单据级明细保留在 ods 层备查。
    """

    __tablename__ = "fact_discount_daily"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    discount_category: Mapped[str] = mapped_column(String(24), primary_key=True)
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    bearer: Mapped[str] = mapped_column(String(16), default="merchant")  # merchant / platform / government


class FactItemSalesDaily(Base):
    """门店×商品×日×餐段 销量与销售额。"""

    __tablename__ = "fact_item_sales_daily"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    item_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    meal_period: Mapped[str] = mapped_column(String(8), primary_key=True, default="")
    qty: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)


class FactMemberDaily(Base):
    """门店×日 会员聚合：新增、活跃、复购、消费与储值。"""

    __tablename__ = "fact_member_daily"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    new_members: Mapped[int] = mapped_column(Integer, default=0)
    active_members: Mapped[int] = mapped_column(Integer, default=0)
    repeat_members: Mapped[int] = mapped_column(Integer, default=0)
    txn_count: Mapped[int] = mapped_column(Integer, default=0)
    txn_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    stored_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    stored_refund: Mapped[float] = mapped_column(Numeric(14, 2), default=0)


class FactMemberTxnDaily(Base):
    """会员×门店×日 消费明细（个人粒度）。

    仅用于明细下钻，按权限与行数上限查询；默认脱敏 member_id。
    """

    __tablename__ = "fact_member_txn_daily"

    member_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    txn_count: Mapped[int] = mapped_column(Integer, default=0)
    txn_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    stored_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    level: Mapped[str] = mapped_column(String(16), default="普通")


class FactMemberKeyMonthly(Base):
    """重点账户月度消费（脱敏 ID 关联）。"""

    __tablename__ = "fact_member_key_monthly"

    member_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    brand_id: Mapped[str] = mapped_column(String(16), index=True)
    visits: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    set_qty: Mapped[int] = mapped_column(Integer, default=0)


class FactDeliveryDaily(Base):
    """门店×平台×日 外卖经营与成本。

    net_sales 为“净销售额”全量口径，net_sales_covered 为已取得成本的覆盖部分；
    毛利率按覆盖部分计算，并单独输出覆盖率，避免把缺失成本当 0。

    列之间的口径边界（改动时务必成对维护，否则毛利率会被放大）：
    - 全量经营：revenue / orders / merchant_discount / platform_subsidy / refund_amount / net_sales；
    - 成本覆盖：net_sales_covered / orders_covered 必须与 food_cost / pack_cost 覆盖同一批订单，
      毛利率 = (net_sales_covered - food_cost - pack_cost) / net_sales_covered；
    - 已结算：commission / ship_fee 为 NULL 表示该行尚未结算，聚合时不得按 0 参与贡献率计算。
    data_status='missing' 表示该行营业数据缺失（补 0 但需在缺失天数中计数），不等于 0 收入。
    """

    __tablename__ = "fact_delivery_daily"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    platform_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    biz_date: Mapped[date] = mapped_column(Date, primary_key=True)
    revenue: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    merchant_discount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    platform_subsidy: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    refund_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    net_sales: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    net_sales_covered: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    orders_covered: Mapped[int] = mapped_column(Integer, default=0)
    food_cost: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    pack_cost: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    # 佣金与商家承担配送费：取平台结算明细；未结算时为 NULL，
    # 该行不计入“扣费后贡献率”的分子分母（避免把缺失费用当 0）。
    commission: Mapped[float | None] = mapped_column(Numeric(14, 2))
    ship_fee: Mapped[float | None] = mapped_column(Numeric(14, 2))
    data_status: Mapped[str] = mapped_column(String(16), default="ok")


class FactDeliverySettleMonthly(Base):
    """门店×平台×月 结算：佣金、商家承担配送费、结算额。

    粒度是“月”，与 FactDeliveryDaily 的日粒度不同，不能直接按日关联；
    settle_status='missing' 表示平台账单尚未回传，是“结算待补”状态的唯一来源，
    聚合日表时通过 commission 是否为 NULL 体现同一事实，两者必须保持一致。
    """

    __tablename__ = "fact_delivery_settle_monthly"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    platform_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    commission: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    ship_fee: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    net_sales_settled: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    settle_status: Mapped[str] = mapped_column(String(16), default="ok")  # ok / missing


class FactDeliveryCostItem(Base):
    """订单×商品 成本明细（用于订单级下钻）。"""

    __tablename__ = "fact_delivery_cost_item"

    order_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    item_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    store_id: Mapped[str] = mapped_column(String(16), index=True)
    platform_id: Mapped[str] = mapped_column(String(16))
    biz_date: Mapped[date] = mapped_column(Date, index=True)
    qty: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    food_cost: Mapped[float | None] = mapped_column(Numeric(14, 2))
    pack_cost: Mapped[float | None] = mapped_column(Numeric(14, 2))
    cost_version: Mapped[str] = mapped_column(String(16), default="m2026")


class FactBudgetMonthly(Base):
    """门店×月 预算（财务下发）。"""

    __tablename__ = "fact_budget_monthly"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    budget_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    caliber: Mapped[str] = mapped_column(String(16), default="net_amount")


class FactReviewSnapshot(Base):
    """门店点评月度快照（1–3.5 星为差评）。"""

    __tablename__ = "fact_review_snapshot"

    store_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)
    rating: Mapped[float] = mapped_column(Numeric(4, 2), default=0)
    dim_service: Mapped[float] = mapped_column(Numeric(4, 2), default=0)
    dim_env: Mapped[float] = mapped_column(Numeric(4, 2), default=0)
    dim_taste: Mapped[float] = mapped_column(Numeric(4, 2), default=0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    bad_count: Mapped[int] = mapped_column(Integer, default=0)
    bad_service: Mapped[int] = mapped_column(Integer, default=0)
    bad_env: Mapped[int] = mapped_column(Integer, default=0)
    bad_taste: Mapped[int] = mapped_column(Integer, default=0)
    bad_wait: Mapped[int] = mapped_column(Integer, default=0)
    bad_price: Mapped[int] = mapped_column(Integer, default=0)
    bad_other: Mapped[int] = mapped_column(Integer, default=0)
    collect_count: Mapped[int] = mapped_column(Integer, default=0)
    checkin_count: Mapped[int] = mapped_column(Integer, default=0)


class FactWechatSnapshot(Base):
    """品牌公众号月度快照。"""

    __tablename__ = "fact_wechat_snapshot"

    brand_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)
    new_follow: Mapped[int] = mapped_column(Integer, default=0)
    unfollow: Mapped[int] = mapped_column(Integer, default=0)
    total_follow: Mapped[int] = mapped_column(Integer, default=0)


class EtlBatch(Base):
    """入仓批次记录，用于展示“最近入仓时间”。"""

    __tablename__ = "etl_batch"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(32), unique=True)
    data_domain: Mapped[str] = mapped_column(String(16))  # sales/member/delivery/review/wechat
    batch_date: Mapped[date] = mapped_column(Date)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="success")
