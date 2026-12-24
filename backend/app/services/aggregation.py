"""指标聚合：所有看板数字的唯一来源。

核心原则（与需求文档 5.3 一致）：
1. 比率不落库，也不在门店层先算后平均；一律“先汇总分子、再汇总分母、最后相除”。
2. 同比只统计可比门店，被排除门店逐店给出原因。
3. 缺失不补 0：缺数据门店不进分子分母，单独计数用于“覆盖 X/Y 家”。
4. 未开通外卖 = 不适用；缺成本 = 待补；缺结算 = 待补；成本口径统一标注“待财务确认”。

本模块只做数据库聚合，不做任何页面拼装。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.models.dim import DimBrand, DimPlatform, DimRegion, DimStore, DimStorePlatform
from app.models.fact import (
    FactBudgetMonthly,
    FactDeliveryDaily,
    FactDeliverySettleMonthly,
    FactDiscountDaily,
    FactItemSalesDaily,
    FactMemberDaily,
    FactMemberKeyMonthly,
    FactReviewSnapshot,
    FactSalesDaily,
    FactWechatSnapshot,
)
from app.services.common import Period, months_between, ratio


# ---------------------------------------------------------------- 维度与门店


def load_store_map(db: Session) -> dict[str, dict]:
    """加载门店维度信息（含品牌、区域名称），供范围解析与展示复用。"""
    rows = db.execute(
        select(
            DimStore.store_id,
            DimStore.store_name,
            DimStore.brand_id,
            DimBrand.brand_name,
            DimBrand.color,
            DimStore.region_id,
            DimRegion.region_name,
            DimStore.city,
            DimStore.open_date,
            DimStore.close_date,
            DimStore.status,
            DimStore.delivery_enabled,
            DimStore.cost_coverage,
        )
        .join(DimBrand, DimBrand.brand_id == DimStore.brand_id)
        .join(DimRegion, DimRegion.region_id == DimStore.region_id)
    ).all()
    result: dict[str, dict] = {}
    for r in rows:
        result[r.store_id] = {
            "store_id": r.store_id,
            "store_name": r.store_name,
            "brand_id": r.brand_id,
            "brand_name": r.brand_name,
            "brand_color": r.color,
            "region_id": r.region_id,
            "region_name": r.region_name,
            "city": r.city,
            "open_date": r.open_date,
            "close_date": r.close_date,
            "status": r.status,
            "delivery_enabled": bool(r.delivery_enabled),
            "cost_coverage": float(r.cost_coverage or 0),
        }
    return result


def filter_store_ids(
    stores: dict[str, dict],
    brand: str = "ALL",
    region: str = "ALL",
    store: str = "ALL",
    allowed: set[str] | None = None,
) -> list[str]:
    """按品牌/区域/门店 + 权限允许集合筛选门店。

    allowed 为 None 表示不限制（管理员视角）；空集合表示无任何可见门店。
    """
    ids = []
    for sid, s in stores.items():
        if allowed is not None and sid not in allowed:
            continue
        if brand != "ALL" and s["brand_id"] != brand:
            continue
        if region != "ALL" and s["region_id"] != region:
            continue
        if store != "ALL" and sid != store:
            continue
        ids.append(sid)
    return sorted(ids)


def load_platforms(db: Session) -> dict[str, dict]:
    """平台维表。"""
    rows = db.execute(select(DimPlatform)).scalars().all()
    return {
        p.platform_id: {
            "platform_id": p.platform_id,
            "platform_name": p.platform_name,
            "commission_rate": float(p.commission_rate or 0),
            "ship_fee_per_order": float(p.ship_fee_per_order or 0),
        }
        for p in rows
    }


def store_platform_status(db: Session, store_ids: list[str]) -> dict[str, set[str]]:
    """门店已开通平台集合，用于判定“不适用”。"""
    if not store_ids:
        return {}
    rows = db.execute(
        select(DimStorePlatform.store_id, DimStorePlatform.platform_id).where(
            DimStorePlatform.store_id.in_(store_ids), DimStorePlatform.enabled.is_(True)
        )
    ).all()
    result: dict[str, set[str]] = {sid: set() for sid in store_ids}
    for r in rows:
        result.setdefault(r.store_id, set()).add(r.platform_id)
    return result


# ---------------------------------------------------------------- 聚合查询


@dataclass(slots=True)
class SalesAgg:
    """营业聚合结果（分子分母齐全）。"""

    gross: float = 0.0
    discount: float = 0.0
    net: float = 0.0
    guests: int = 0
    orders: int = 0
    store_count: int = 0          # 有数据的门店数
    missing_days: int = 0         # data_status=missing 的天数
    daily: list[dict] = field(default_factory=list)


def aggregate_sales(db: Session, store_ids: list[str], period: Period) -> SalesAgg:
    """按区间汇总营业数据，并返回按日趋势。"""
    if not store_ids:
        return SalesAgg()

    base_filters = (
        FactSalesDaily.store_id.in_(store_ids),
        FactSalesDaily.biz_date >= period.start,
        FactSalesDaily.biz_date <= period.end,
    )

    total = db.execute(
        select(
            func.coalesce(func.sum(FactSalesDaily.gross_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.discount_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.net_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.guest_count), 0),
            func.coalesce(func.sum(FactSalesDaily.order_count), 0),
            func.count(func.distinct(FactSalesDaily.store_id)),
            func.coalesce(
                func.sum(case((FactSalesDaily.data_status == "missing", 1), else_=0)), 0
            ),
        ).where(*base_filters)
    ).one()

    daily_rows = db.execute(
        select(
            FactSalesDaily.biz_date,
            func.coalesce(func.sum(FactSalesDaily.net_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.gross_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.guest_count), 0),
        )
        .where(*base_filters)
        .group_by(FactSalesDaily.biz_date)
        .order_by(FactSalesDaily.biz_date)
    ).all()

    return SalesAgg(
        gross=float(total[0]),
        discount=float(total[1]),
        net=float(total[2]),
        guests=int(total[3]),
        orders=int(total[4]),
        store_count=int(total[5]),
        missing_days=int(total[6]),
        daily=[
            {"date": r[0].strftime("%Y-%m-%d"), "net": float(r[1]), "gross": float(r[2]), "guests": int(r[3])}
            for r in daily_rows
        ],
    )


def aggregate_sales_by_store(db: Session, store_ids: list[str], period: Period) -> dict[str, SalesAgg]:
    """按门店汇总营业数据（用于排行与门店表）。"""
    if not store_ids:
        return {}
    rows = db.execute(
        select(
            FactSalesDaily.store_id,
            func.coalesce(func.sum(FactSalesDaily.gross_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.discount_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.net_amount), 0),
            func.coalesce(func.sum(FactSalesDaily.guest_count), 0),
            func.coalesce(func.sum(FactSalesDaily.order_count), 0),
            func.coalesce(
                func.sum(case((FactSalesDaily.data_status == "missing", 1), else_=0)), 0
            ),
        )
        .where(
            FactSalesDaily.store_id.in_(store_ids),
            FactSalesDaily.biz_date >= period.start,
            FactSalesDaily.biz_date <= period.end,
        )
        .group_by(FactSalesDaily.store_id)
    ).all()
    return {
        r[0]: SalesAgg(
            gross=float(r[1]),
            discount=float(r[2]),
            net=float(r[3]),
            guests=int(r[4]),
            orders=int(r[5]),
            store_count=1 if float(r[3]) > 0 else 0,
            missing_days=int(r[6]),
        )
        for r in rows
    }


def aggregate_discount_categories(db: Session, store_ids: list[str], period: Period) -> dict[str, float]:
    """按优惠分类汇总，用于折扣结构图。"""
    if not store_ids:
        return {}
    rows = db.execute(
        select(
            FactDiscountDaily.discount_category,
            func.coalesce(func.sum(FactDiscountDaily.amount), 0),
        )
        .where(
            FactDiscountDaily.store_id.in_(store_ids),
            FactDiscountDaily.biz_date >= period.start,
            FactDiscountDaily.biz_date <= period.end,
        )
        .group_by(FactDiscountDaily.discount_category)
        .order_by(func.sum(FactDiscountDaily.amount).desc())
    ).all()
    return {r[0]: float(r[1]) for r in rows}


@dataclass(slots=True)
class DeliveryAgg:
    """外卖聚合结果。

    net_sales_covered 为已取得成本的部分；毛利率 = 毛利额 / net_sales_covered。
    net_sales_settled 为已取得佣金与配送费的部分；贡献率以其为分母。
    """

    revenue: float = 0.0
    orders: int = 0
    merchant_discount: float = 0.0
    platform_subsidy: float = 0.0
    refund: float = 0.0
    net_sales: float = 0.0
    net_sales_covered: float = 0.0
    orders_covered: int = 0
    food_cost: float = 0.0
    pack_cost: float = 0.0
    commission: float = 0.0
    ship_fee: float = 0.0
    net_sales_settled: float = 0.0
    orders_settled: int = 0

    @property
    def gross_profit(self) -> float:
        """毛利额 = 净销售额(覆盖) − 食材成本 − 包装费。"""
        return self.net_sales_covered - self.food_cost - self.pack_cost

    @property
    def contribution(self) -> float:
        """扣费后贡献额 = 毛利额(已结算部分) − 佣金 − 商家承担配送费。"""
        gross_settled = self.net_sales_settled - self.food_cost_settled - self.pack_cost_settled
        return gross_settled - self.commission - self.ship_fee

    # 为了让贡献额只用“已结算”口径，单独记录已结算部分对应的成本
    food_cost_settled: float = 0.0
    pack_cost_settled: float = 0.0


def _delivery_select(store_ids: list[str], period: Period, platform: str) -> list:
    """构造外卖查询条件。"""
    conditions = [
        FactDeliveryDaily.store_id.in_(store_ids),
        FactDeliveryDaily.biz_date >= period.start,
        FactDeliveryDaily.biz_date <= period.end,
    ]
    if platform and platform != "ALL":
        conditions.append(FactDeliveryDaily.platform_id == platform)
    return conditions


def aggregate_delivery(
    db: Session, store_ids: list[str], period: Period, platform: str = "ALL"
) -> DeliveryAgg:
    """按区间汇总外卖经营、成本与费用。

    三种口径并存，取数方必须按各自字段成对使用，不能交叉相除：
    - 全量经营：revenue / orders / net_sales / 补贴 / 退款，覆盖全部外卖行；
    - 成本已覆盖：net_sales_covered / orders_covered 与 food_cost / pack_cost，毛利率分母为 net_sales_covered；
    - 结算已覆盖：以 commission 非空（= 平台月结账单已回传）为判定条件，
      单独累加 net_sales_settled / orders_settled / food_cost_settled / pack_cost_settled，
      扣费后贡献额的分母为 net_sales_settled。

    注意：commission / ship_fee 两列本身只由已结算行产生，因此求和后天然属于“已结算”口径；
    未结算行的成本不计入 any “settled” 字段，也不会被算进贡献额，避免把“没结算”误算成“零费用”。
    """
    if not store_ids:
        return DeliveryAgg()
    cond = _delivery_select(store_ids, period, platform)

    row = db.execute(
        select(
            func.coalesce(func.sum(FactDeliveryDaily.revenue), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders), 0),
            func.coalesce(func.sum(FactDeliveryDaily.merchant_discount), 0),
            func.coalesce(func.sum(FactDeliveryDaily.platform_subsidy), 0),
            func.coalesce(func.sum(FactDeliveryDaily.refund_amount), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.food_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.pack_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.commission), 0),
            func.coalesce(func.sum(FactDeliveryDaily.ship_fee), 0),
            # 已结算部分：commission 非空的行
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.net_sales_covered),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.orders_covered),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.food_cost),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.pack_cost),
                        else_=0,
                    )
                ),
                0,
            ),
        ).where(*cond)
    ).one()

    return DeliveryAgg(
        revenue=float(row[0]),
        orders=int(row[1]),
        merchant_discount=float(row[2]),
        platform_subsidy=float(row[3]),
        refund=float(row[4]),
        net_sales=float(row[5]),
        net_sales_covered=float(row[6]),
        orders_covered=int(row[7]),
        food_cost=float(row[8]),
        pack_cost=float(row[9]),
        commission=float(row[10]),
        ship_fee=float(row[11]),
        net_sales_settled=float(row[12]),
        orders_settled=int(row[13]),
        food_cost_settled=float(row[14]),
        pack_cost_settled=float(row[15]),
    )


def aggregate_delivery_by_store(
    db: Session, store_ids: list[str], period: Period, platform: str = "ALL"
) -> dict[str, DeliveryAgg]:
    """按门店汇总外卖。

    返回的 DeliveryAgg 只含“全量经营 + 成本覆盖 + 已结算费用”字段；
    与 aggregate_delivery 不同，这里不汇总 merchant_discount / platform_subsidy / refund，
    因为门店对比与排行表只用规模、增速与毛利率，不需要折扣结构。若后续新增需要这些字段的视图，
    必须同步在此查询补齐，否则门店级与全店级数字会对不上。
    """
    if not store_ids:
        return {}
    cond = _delivery_select(store_ids, period, platform)
    rows = db.execute(
        select(
            FactDeliveryDaily.store_id,
            func.coalesce(func.sum(FactDeliveryDaily.revenue), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.food_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.pack_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.commission), 0),
            func.coalesce(func.sum(FactDeliveryDaily.ship_fee), 0),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.net_sales_covered),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.orders_covered),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .where(*cond)
        .group_by(FactDeliveryDaily.store_id)
    ).all()

    result: dict[str, DeliveryAgg] = {}
    for r in rows:
        result[r[0]] = DeliveryAgg(
            revenue=float(r[1]),
            orders=int(r[2]),
            net_sales=float(r[3]),
            net_sales_covered=float(r[4]),
            orders_covered=int(r[5]),
            food_cost=float(r[6]),
            pack_cost=float(r[7]),
            commission=float(r[8]),
            ship_fee=float(r[9]),
            net_sales_settled=float(r[10]),
            orders_settled=int(r[11]),
        )
    return result


def aggregate_delivery_by_platform(
    db: Session, store_ids: list[str], period: Period, platform: str = "ALL"
) -> dict[str, DeliveryAgg]:
    """按平台汇总外卖，用于平台对比表。

    与 aggregate_delivery_by_store 采用同一组指标列，保证“平台对比表”与“门店外卖表”的同口径可核对；
    当 platform 参数传入具体平台时，返回的字典只会包含该平台一个键。
    """
    if not store_ids:
        return {}
    cond = _delivery_select(store_ids, period, platform)
    rows = db.execute(
        select(
            FactDeliveryDaily.platform_id,
            func.coalesce(func.sum(FactDeliveryDaily.revenue), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales), 0),
            func.coalesce(func.sum(FactDeliveryDaily.net_sales_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders_covered), 0),
            func.coalesce(func.sum(FactDeliveryDaily.food_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.pack_cost), 0),
            func.coalesce(func.sum(FactDeliveryDaily.commission), 0),
            func.coalesce(func.sum(FactDeliveryDaily.ship_fee), 0),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.net_sales_covered),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (FactDeliveryDaily.commission.isnot(None), FactDeliveryDaily.orders_covered),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .where(*cond)
        .group_by(FactDeliveryDaily.platform_id)
    ).all()

    result: dict[str, DeliveryAgg] = {}
    for r in rows:
        result[r[0]] = DeliveryAgg(
            revenue=float(r[1]),
            orders=int(r[2]),
            net_sales=float(r[3]),
            net_sales_covered=float(r[4]),
            orders_covered=int(r[5]),
            food_cost=float(r[6]),
            pack_cost=float(r[7]),
            commission=float(r[8]),
            ship_fee=float(r[9]),
            net_sales_settled=float(r[10]),
            orders_settled=int(r[11]),
        )
    return result


@dataclass(slots=True)
class MemberAgg:
    """会员聚合。"""

    new_members: int = 0
    active_members: int = 0
    repeat_members: int = 0
    txn_count: int = 0
    txn_amount: float = 0.0
    stored_amount: float = 0.0
    stored_refund: float = 0.0


def aggregate_member(db: Session, store_ids: list[str], period: Period) -> MemberAgg:
    """会员指标汇总。

    活跃/复购/新增为门店日表逐日相加的结果，属于“人次”口径，跨天不能去重；
    因此这些字段只能用于单日或按天平均的趋势展示，不能当作区间唯一会员数对外引用。
    储值金额与退款分别返回，储值净流入 = stored_amount - stored_refund 由展示层自行计算，
    不在库中落“净额”列，保持比率/派生指标不落库的统一原则。
    """
    if not store_ids:
        return MemberAgg()
    row = db.execute(
        select(
            func.coalesce(func.sum(FactMemberDaily.new_members), 0),
            func.coalesce(func.sum(FactMemberDaily.active_members), 0),
            func.coalesce(func.sum(FactMemberDaily.repeat_members), 0),
            func.coalesce(func.sum(FactMemberDaily.txn_count), 0),
            func.coalesce(func.sum(FactMemberDaily.txn_amount), 0),
            func.coalesce(func.sum(FactMemberDaily.stored_amount), 0),
            func.coalesce(func.sum(FactMemberDaily.stored_refund), 0),
        ).where(
            FactMemberDaily.store_id.in_(store_ids),
            FactMemberDaily.biz_date >= period.start,
            FactMemberDaily.biz_date <= period.end,
        )
    ).one()
    return MemberAgg(
        new_members=int(row[0]),
        active_members=int(row[1]),
        repeat_members=int(row[2]),
        txn_count=int(row[3]),
        txn_amount=float(row[4]),
        stored_amount=float(row[5]),
        stored_refund=float(row[6]),
    )


def aggregate_key_accounts(db: Session, store_ids: list[str], period: Period) -> dict:
    """重点账户消费汇总（默认脱敏 ID，明细需单独授权）。

    member_id 在此已是脱敏后的编号，真实姓名/手机号不进入本接口；
    需要查看可识别身份的重点账户明细时，走单独的授权接口，避免权限被本聚合函数隐式放大。
    数据粒度为月度，区间跨月时按整月取数，与门店日表口径不同，前端需注明“月度快照”。
    """
    if not store_ids:
        return {"rows": [], "total": 0.0}
    # 重点账户表为月度粒度，取区间覆盖的月份
    months = months_between(period.start, period.end)
    rows = db.execute(
        select(
            FactMemberKeyMonthly.member_id,
            FactMemberKeyMonthly.store_id,
            FactMemberKeyMonthly.brand_id,
            func.coalesce(func.sum(FactMemberKeyMonthly.visits), 0),
            func.coalesce(func.sum(FactMemberKeyMonthly.amount), 0),
            func.coalesce(func.sum(FactMemberKeyMonthly.set_qty), 0),
        )
        .where(
            FactMemberKeyMonthly.store_id.in_(store_ids),
            FactMemberKeyMonthly.month.in_(months),
        )
        .group_by(
            FactMemberKeyMonthly.member_id,
            FactMemberKeyMonthly.store_id,
            FactMemberKeyMonthly.brand_id,
        )
        .order_by(func.sum(FactMemberKeyMonthly.amount).desc())
    ).all()
    detail = [
        {
            "member_id": r[0],
            "store_id": r[1],
            "brand_id": r[2],
            "visits": int(r[3]),
            "amount": float(r[4]),
            "set_qty": int(r[5]),
        }
        for r in rows
    ]
    return {"rows": detail, "total": sum(x["amount"] for x in detail)}


def aggregate_budget(db: Session, store_ids: list[str], period: Period) -> dict:
    """预算与完成情况。

    预算为月度下发，按“区间覆盖的自然日 / 当月自然日”折算到实际区间，
    避免半月与整月预算直接比较造成完成率失真。
    """
    if not store_ids:
        return {"budget": 0.0, "elapsed_days": 0, "total_days": 0, "progress": None}
    from calendar import monthrange

    budget_total = 0.0
    elapsed = 0
    total = 0
    cursor = period.start.replace(day=1)
    while cursor <= period.end:
        month = cursor.strftime("%Y-%m")
        days_in_month = monthrange(cursor.year, cursor.month)[1]
        seg_start = max(period.start, cursor)
        seg_end = min(period.end, date(cursor.year, cursor.month, days_in_month))
        seg_days = (seg_end - seg_start).days + 1
        month_budget = db.execute(
            select(func.coalesce(func.sum(FactBudgetMonthly.budget_amount), 0)).where(
                FactBudgetMonthly.store_id.in_(store_ids), FactBudgetMonthly.month == month
            )
        ).scalar_one()
        # 按月折算：区间覆盖天数 / 当月自然日
        budget_total += float(month_budget) * seg_days / days_in_month
        elapsed += seg_days
        # 时间进度分母：区间覆盖到的所有自然月天数之和
        total += days_in_month
        cursor = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)

    return {
        "budget": round(budget_total, 2),
        "elapsed_days": elapsed,
        "total_days": total,
        "progress": round(elapsed / total, 4) if total else None,
    }


# ---------------------------------------------------------------- 可比门店


def comparable_stores(
    db: Session, store_ids: list[str], stores: dict[str, dict], period: Period
) -> dict:
    """计算同比可比门店。

    排除原因（逐店给出）：
    - 基期未开业：门店开业日期晚于基期结束
    - 本期前已闭店：闭店日期早于本期开始
    - 本期无营业数据 / 基期无营业数据
    """
    prior = period.previous_year()
    if not store_ids:
        return {"comparable": [], "excluded": [], "prior": prior}

    current_has = {
        r[0]
        for r in db.execute(
            select(func.distinct(FactSalesDaily.store_id)).where(
                FactSalesDaily.store_id.in_(store_ids),
                FactSalesDaily.biz_date >= period.start,
                FactSalesDaily.biz_date <= period.end,
                FactSalesDaily.net_amount > 0,
            )
        ).all()
    }
    prior_has = {
        r[0]
        for r in db.execute(
            select(func.distinct(FactSalesDaily.store_id)).where(
                FactSalesDaily.store_id.in_(store_ids),
                FactSalesDaily.biz_date >= prior.start,
                FactSalesDaily.biz_date <= prior.end,
                FactSalesDaily.net_amount > 0,
            )
        ).all()
    }

    comparable: list[str] = []
    excluded: list[dict] = []
    for sid in store_ids:
        s = stores[sid]
        reason = None
        if s["status"] == "closed":
            # 商户中心禁用/闭店的门店一律不参与同比：禁用门店无事实数据，
            # 即使所选期间早于闭店日期也不应把“停用门店 0 流水”带进基期/本期；
            # 这一条放在开业日期判断之前，保证闭店原因优先展示
            reason = "门店已停用/闭店"
        elif s["open_date"] and s["open_date"] > prior.end:
            reason = "基期未开业（新店，不可比）"
        elif s["close_date"] and s["close_date"] < period.start:
            reason = "本期前已闭店"
        elif sid not in current_has:
            reason = "本期无营业数据"
        elif sid not in prior_has:
            reason = "基期无营业数据"
        if reason:
            excluded.append({"store_id": sid, "store_name": s["store_name"], "reason": reason})
        else:
            comparable.append(sid)

    return {"comparable": comparable, "excluded": excluded, "prior": prior}


def check_delivery_status(
    db: Session, store_ids: list[str], stores: dict[str, dict], period: Period
) -> dict:
    """外卖状态：不适用、成本待补、结算待补。

    判定规则（与需求文档“缺失不补 0”一致，供前端在覆盖数旁展示口径提示）：
    - not_applicable：门店未开通外卖（DimStore.delivery_enabled=False）或区间内无任何外卖流水，
      这些门店不进入外卖指标的分母；
    - pending_cost：成本覆盖订单占比 < 90%（orders_covered / orders），毛利率只能按已覆盖部分计算；
    - pending_settle：区间覆盖的月份里存在 settle_status='missing' 的结算记录，贡献额暂按已结算部分展示。

    阈值 90% 是业务约定的展示门槛：低于该值即认为成本缺口大到足以影响结论，必须显式提示“待补”。
    """
    if not store_ids:
        return {"not_applicable": [], "pending_cost": [], "pending_settle": []}

    active = {
        r[0]
        for r in db.execute(
            select(func.distinct(FactDeliveryDaily.store_id)).where(
                FactDeliveryDaily.store_id.in_(store_ids),
                FactDeliveryDaily.biz_date >= period.start,
                FactDeliveryDaily.biz_date <= period.end,
                FactDeliveryDaily.revenue > 0,
            )
        ).all()
    }
    cost_rows = db.execute(
        select(
            FactDeliveryDaily.store_id,
            func.coalesce(func.sum(FactDeliveryDaily.orders), 0),
            func.coalesce(func.sum(FactDeliveryDaily.orders_covered), 0),
        )
        .where(
            FactDeliveryDaily.store_id.in_(store_ids),
            FactDeliveryDaily.biz_date >= period.start,
            FactDeliveryDaily.biz_date <= period.end,
        )
        .group_by(FactDeliveryDaily.store_id)
    ).all()
    pending_cost = [
        r[0] for r in cost_rows if int(r[1]) > 0 and (int(r[2]) / int(r[1])) < 0.9
    ]

    months = []
    cursor = period.start.replace(day=1)
    while cursor <= period.end:
        months.append(cursor.strftime("%Y-%m"))
        cursor = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)
    settle_rows = db.execute(
        select(func.distinct(FactDeliverySettleMonthly.store_id)).where(
            FactDeliverySettleMonthly.store_id.in_(store_ids),
            FactDeliverySettleMonthly.month.in_(months),
            FactDeliverySettleMonthly.settle_status == "missing",
        )
    ).all()
    pending_settle = [r[0] for r in settle_rows]

    not_applicable = [
        sid for sid in store_ids if sid not in active or not stores[sid]["delivery_enabled"]
    ]
    return {
        "not_applicable": not_applicable,
        "pending_cost": pending_cost,
        "pending_settle": pending_settle,
    }


# ---------------------------------------------------------------- 口碑与公众号


def aggregate_reviews(db: Session, store_ids: list[str], period: Period) -> dict:
    """点评快照：取区间内最新一期快照，指标按评价量加权。

    只取 snapshot_date <= period.end 的最近一期（而不是区间内所有快照求和），
    因为点评星级/评价数本身就是平台侧的累计快照，跨期相加会重复计数。
    集团与门店总分按 review_count 加权，避免小门店与大门店同权导致均值失真；
    当区间内无快照时返回 None 值而不是 0，前端应显示“暂无数据”。
    """
    if not store_ids:
        return {"rating": None, "bad_rate": None, "rows": []}
    snapshot_date: date | None = db.execute(
        select(func.max(FactReviewSnapshot.snapshot_date)).where(
            FactReviewSnapshot.store_id.in_(store_ids),
            FactReviewSnapshot.snapshot_date <= period.end,
        )
    ).scalar_one_or_none()
    if snapshot_date is None:
        return {"rating": None, "bad_rate": None, "rows": [], "snapshot_date": None}

    rows = db.execute(
        select(FactReviewSnapshot).where(
            FactReviewSnapshot.store_id.in_(store_ids),
            FactReviewSnapshot.snapshot_date == snapshot_date,
        )
    ).scalars().all()

    detail = []
    for r in rows:
        detail.append(
            {
                "store_id": r.store_id,
                "rating": float(r.rating or 0),
                "dim_service": float(r.dim_service or 0),
                "dim_env": float(r.dim_env or 0),
                "dim_taste": float(r.dim_taste or 0),
                "review_count": int(r.review_count or 0),
                "bad_count": int(r.bad_count or 0),
                "bad_rate": ratio(int(r.bad_count or 0), int(r.review_count or 0)),
                "collect_count": int(r.collect_count or 0),
                "checkin_count": int(r.checkin_count or 0),
                "themes": {
                    "服务": int(r.bad_service or 0),
                    "环境卫生": int(r.bad_env or 0),
                    "菜品口味": int(r.bad_taste or 0),
                    "等位时长": int(r.bad_wait or 0),
                    "价格": int(r.bad_price or 0),
                    "其他": int(r.bad_other or 0),
                },
            }
        )

    total_reviews = sum(d["review_count"] for d in detail)
    total_bad = sum(d["bad_count"] for d in detail)
    themes: dict[str, int] = {}
    for d in detail:
        for k, v in d["themes"].items():
            themes[k] = themes.get(k, 0) + v

    def weighted(field: str) -> float | None:
        if total_reviews == 0:
            return None
        return sum(d[field] * d["review_count"] for d in detail) / total_reviews

    return {
        "snapshot_date": snapshot_date.strftime("%Y-%m-%d"),
        "rating": weighted("rating"),
        "dim_service": weighted("dim_service"),
        "dim_env": weighted("dim_env"),
        "dim_taste": weighted("dim_taste"),
        "review_count": total_reviews,
        "bad_count": total_bad,
        "bad_rate": ratio(total_bad, total_reviews),
        "themes": themes,
        "collect_total": sum(d["collect_count"] for d in detail),
        "checkin_total": sum(d["checkin_count"] for d in detail),
        "rows": detail,
    }


def aggregate_wechat(db: Session, brand_ids: list[str], months: list[str]) -> list[dict]:
    """公众号月度净增。"""
    if not brand_ids or not months:
        return []
    # 快照日期按“当月最后一天”落库（与点评快照同约定），窗口必须覆盖到该月最后一天：
    # 早期写成 <= 当月 28 号，29/30/31 天的月份快照永远取不到（导入公众号快照后营销页仍为空）。
    # 这里取上界 = 末月最后一天（由 month_end 计算），既覆盖月末快照，也不会误纳入下月数据。
    from app.services.common import month_end

    rows = db.execute(
        select(
            FactWechatSnapshot.snapshot_date,
            func.coalesce(func.sum(FactWechatSnapshot.new_follow), 0),
            func.coalesce(func.sum(FactWechatSnapshot.unfollow), 0),
        )
        .where(
            FactWechatSnapshot.brand_id.in_(brand_ids),
            FactWechatSnapshot.snapshot_date >= date(int(months[0][:4]), int(months[0][5:7]), 1),
            FactWechatSnapshot.snapshot_date <= month_end(months[-1]),
        )
        .group_by(FactWechatSnapshot.snapshot_date)
        .order_by(FactWechatSnapshot.snapshot_date)
    ).all()
    return [
        {
            "month": r[0].strftime("%Y-%m"),
            "new_follow": int(r[1]),
            "unfollow": int(r[2]),
            "net": int(r[1]) - int(r[2]),
        }
        for r in rows
    ]


# ---------------------------------------------------------------- 商品


def aggregate_items(
    db: Session,
    store_ids: list[str],
    period: Period,
    category: str = "ALL",
    meal_period: str = "ALL",
) -> list[dict]:
    """商品/套餐销售聚合（含占比与排名）。

    share 的分母是全量商品销售额（未按 category/meal_period 过滤），
    这样筛品类时看到的“占比”仍是对全店的贡献，不会因为筛选而被放大成 100%；
    排名在筛选后再编号，用于看“某品类内部的 Top N”。
    菜品维表缺失的商品会被跳过（item is None），因此各商品金额之和可能略小于营业净额。
    """
    if not store_ids:
        return []
    stmt: Select = (
        select(
            FactItemSalesDaily.item_id,
            func.coalesce(func.sum(FactItemSalesDaily.qty), 0),
            func.coalesce(func.sum(FactItemSalesDaily.amount), 0),
        )
        .where(
            FactItemSalesDaily.store_id.in_(store_ids),
            FactItemSalesDaily.biz_date >= period.start,
            FactItemSalesDaily.biz_date <= period.end,
        )
        .group_by(FactItemSalesDaily.item_id)
    )
    rows = db.execute(stmt).all()

    from app.models.dim import DimItem  # 局部导入避免循环

    items = {
        i.item_id: i
        for i in db.execute(select(DimItem).where(DimItem.item_id.in_([r[0] for r in rows]))).scalars()
    }
    total = sum(float(r[2]) for r in rows)
    result = []
    for r in rows:
        item = items.get(r[0])
        if item is None:
            continue
        if category != "ALL" and item.sub_category != category:
            continue
        if meal_period != "ALL" and item.meal_period and item.meal_period != meal_period:
            continue
        amount = float(r[2])
        result.append(
            {
                "item_id": r[0],
                "item_name": item.item_name,
                "brand_id": item.brand_id,
                "item_type": item.item_type,
                "category": item.category,
                "sub_category": item.sub_category,
                "meal_period": item.meal_period,
                "audience": item.audience,
                "price": float(item.price or 0),
                "qty": float(r[1]),
                "amount": amount,
                "share": ratio(amount, total),
            }
        )
    result.sort(key=lambda x: x["amount"], reverse=True)
    for index, row in enumerate(result, start=1):
        row["rank"] = index
    return result

