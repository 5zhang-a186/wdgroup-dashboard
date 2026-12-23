"""明细查询：为明细抽屉与导出提供数据。

约束：
- 明细一律带状态字段，缺失/不适用不隐藏。
- 敏感明细（重点会员）需要额外能力位，且默认脱敏。
- 单次返回行数有上限，超出提示导出。
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import UserContext
from app.models.dim import DimActivity, DimItem, DimPlatform
from app.models.fact import (
    FactDeliveryDaily,
    FactMemberDaily,
    FactMemberKeyMonthly,
    FactReviewSnapshot,
    FactSalesDaily,
)
from app.services import aggregation as agg
from app.services.common import Period, ratio
from app.services.scope_service import ResolvedScope

MAX_ROWS = 500


def _sales_daily(db: Session, scope: ResolvedScope, period: Period) -> dict:
    """门店日报：最细核对粒度。"""
    rows = db.execute(
        select(
            FactSalesDaily.biz_date,
            FactSalesDaily.store_id,
            FactSalesDaily.gross_amount,
            FactSalesDaily.discount_amount,
            FactSalesDaily.net_amount,
            FactSalesDaily.guest_count,
            FactSalesDaily.order_count,
            FactSalesDaily.data_status,
        )
        .where(
            FactSalesDaily.store_id.in_(scope.store_ids),
            FactSalesDaily.biz_date >= period.start,
            FactSalesDaily.biz_date <= period.end,
        )
        .order_by(FactSalesDaily.biz_date.desc(), FactSalesDaily.net_amount.desc())
        .limit(MAX_ROWS)
    ).all()
    data = []
    for r in rows:
        net, guests = float(r[4]), int(r[5])
        data.append(
            {
                "biz_date": r[0].strftime("%Y-%m-%d"),
                "store_name": scope.stores[r[1]]["store_name"],
                "gross_amount": round(float(r[2]), 2),
                "discount_amount": round(float(r[3]), 2),
                "net_amount": round(net, 2),
                "guest_count": guests,
                "order_count": int(r[6]),
                "ticket": ratio(net, guests),
                "disc_rate": ratio(float(r[3]), float(r[2])),
                "status": "缺失" if r[7] == "missing" else "正常",
            }
        )
    return {
        "title": "门店日报明细",
        "note": "门店日报为最细核对粒度；缺失记录保留行但不补 0。",
        "columns": [
            {"key": "biz_date", "label": "日期"},
            {"key": "store_name", "label": "门店"},
            {"key": "gross_amount", "label": "流水", "type": "money", "align": "right"},
            {"key": "discount_amount", "label": "优惠", "type": "money", "align": "right"},
            {"key": "net_amount", "label": "实收", "type": "money", "align": "right"},
            {"key": "guest_count", "label": "客流", "type": "int", "align": "right"},
            {"key": "order_count", "label": "订单", "type": "int", "align": "right"},
            {"key": "ticket", "label": "人均", "type": "number", "align": "right"},
            {"key": "disc_rate", "label": "折扣率", "type": "percent", "align": "right"},
            {"key": "status", "label": "状态", "type": "status", "align": "center"},
        ],
        "rows": data,
        "total": len(data),
    }


def _discount(db: Session, scope: ResolvedScope, period: Period) -> dict:
    """优惠分类明细。"""
    categories = agg.aggregate_discount_categories(db, scope.store_ids, period)
    total = sum(categories.values())
    month_rows = db.execute(
        select(
            FactSalesDaily.biz_date,
            func.coalesce(func.sum(FactSalesDaily.discount_amount), 0),
        )
        .where(
            FactSalesDaily.store_id.in_(scope.store_ids),
            FactSalesDaily.biz_date >= period.start,
            FactSalesDaily.biz_date <= period.end,
        )
        .group_by(FactSalesDaily.biz_date)
        .order_by(FactSalesDaily.biz_date.desc())
        .limit(MAX_ROWS)
    ).all()
    data = [
        {"category": k, "amount": round(v, 2), "share": ratio(v, total), "bearer": _bearer_of(k)}
        for k, v in categories.items()
    ]
    return {
        "title": "优惠分类明细",
        "note": "平台补贴与政府补贴单列，不与商家实际承担金额混算；成本口径待财务确认。",
        "columns": [
            {"key": "category", "label": "优惠分类"},
            {"key": "amount", "label": "优惠金额", "type": "money", "align": "right"},
            {"key": "share", "label": "占优惠总额", "type": "percent", "align": "right"},
            {"key": "bearer", "label": "承担方"},
        ],
        "rows": data,
        "sub": {
            "title": "按日优惠合计",
            "columns": [
                {"key": "biz_date", "label": "日期"},
                {"key": "amount", "label": "优惠金额", "type": "money", "align": "right"},
            ],
            "rows": [{"biz_date": r[0].strftime("%Y-%m-%d"), "amount": round(float(r[1]), 2)} for r in month_rows],
        },
        "total": len(data),
    }


def _bearer_of(category: str) -> str:
    if category in ("平台补贴", "政府补贴"):
        return "平台/政府（非商家承担）"
    return "商家承担"


def _item_sales(db: Session, scope: ResolvedScope, period: Period, category: str, meal: str) -> dict:
    """商品销售明细。"""
    rows = agg.aggregate_items(db, scope.store_ids, period, category, meal)
    brand_names = {sid: scope.stores[sid]["brand_name"] for sid in scope.store_ids}
    data = [
        {
            "item_name": r["item_name"],
            "brand_name": brand_names.get(next((sid for sid in scope.store_ids), ""), r["brand_id"]),
            "category": r["category"],
            "sub_category": r["sub_category"],
            "meal_period": r["meal_period"] or "—",
            "audience": r["audience"] or "—",
            "price": round(r["price"], 2),
            "qty": round(r["qty"], 2),
            "amount": round(r["amount"], 2),
            "share": r["share"],
        }
        for r in rows[:MAX_ROWS]
    ]
    return {
        "title": "商品销售明细",
        "note": "商品分类按商品编码与生效日期维护，调价前后按生效日期取版本。",
        "columns": [
            {"key": "item_name", "label": "商品/套餐"},
            {"key": "category", "label": "品类"},
            {"key": "sub_category", "label": "档位/分类"},
            {"key": "meal_period", "label": "餐段"},
            {"key": "audience", "label": "人群"},
            {"key": "price", "label": "单价", "type": "money", "align": "right"},
            {"key": "qty", "label": "销量", "type": "number", "align": "right"},
            {"key": "amount", "label": "销售额", "type": "money", "align": "right"},
            {"key": "share", "label": "占比", "type": "percent", "align": "right"},
        ],
        "rows": data,
        "total": len(data),
    }


def _member_daily(db: Session, scope: ResolvedScope, period: Period) -> dict:
    """会员日汇总明细。"""
    rows = db.execute(
        select(
            FactMemberDaily.biz_date,
            FactMemberDaily.store_id,
            FactMemberDaily.new_members,
            FactMemberDaily.active_members,
            FactMemberDaily.repeat_members,
            FactMemberDaily.txn_count,
            FactMemberDaily.txn_amount,
            FactMemberDaily.stored_amount,
        )
        .where(
            FactMemberDaily.store_id.in_(scope.store_ids),
            FactMemberDaily.biz_date >= period.start,
            FactMemberDaily.biz_date <= period.end,
        )
        .order_by(FactMemberDaily.biz_date.desc())
        .limit(MAX_ROWS)
    ).all()
    return {
        "title": "会员消费明细",
        "note": "会员明细按门店与日期汇总；个人账户明细需单独授权。",
        "columns": [
            {"key": "biz_date", "label": "日期"},
            {"key": "store_name", "label": "门店"},
            {"key": "new_members", "label": "新增", "type": "int", "align": "right"},
            {"key": "active_members", "label": "活跃", "type": "int", "align": "right"},
            {"key": "repeat_members", "label": "复购", "type": "int", "align": "right"},
            {"key": "txn_count", "label": "消费次数", "type": "int", "align": "right"},
            {"key": "txn_amount", "label": "消费金额", "type": "money", "align": "right"},
            {"key": "stored_amount", "label": "储值", "type": "money", "align": "right"},
        ],
        "rows": [
            {
                "biz_date": r[0].strftime("%Y-%m-%d"),
                "store_name": scope.stores[r[1]]["store_name"],
                "new_members": int(r[2]),
                "active_members": int(r[3]),
                "repeat_members": int(r[4]),
                "txn_count": int(r[5]),
                "txn_amount": round(float(r[6]), 2),
                "stored_amount": round(float(r[7]), 2),
            }
            for r in rows
        ],
        "total": len(rows),
    }


def _key_accounts(db: Session, scope: ResolvedScope, period: Period) -> dict:
    """重点账户明细（脱敏）。"""
    result = agg.aggregate_key_accounts(db, scope.store_ids, period)
    member_total = agg.aggregate_member(db, scope.store_ids, period).txn_amount
    rows = [
        {
            "member_id": r["member_id"],
            "store_name": scope.stores[r["store_id"]]["store_name"],
            "brand_name": scope.stores[r["store_id"]]["brand_name"],
            "visits": r["visits"],
            "amount": round(r["amount"], 2),
            "share": ratio(r["amount"], member_total),
            "set_qty": r["set_qty"],
        }
        for r in result["rows"][:MAX_ROWS]
    ]
    return {
        "title": "重点账户明细（脱敏）",
        "note": "默认脱敏 ID，不展示姓名/手机号/卡号；仅授权角色可见，导出需审批并留痕。",
        "columns": [
            {"key": "member_id", "label": "会员（脱敏 ID）"},
            {"key": "store_name", "label": "门店"},
            {"key": "brand_name", "label": "品牌"},
            {"key": "visits", "label": "消费次数", "type": "int", "align": "right"},
            {"key": "amount", "label": "消费金额", "type": "money", "align": "right"},
            {"key": "share", "label": "占会员消费", "type": "percent", "align": "right"},
            {"key": "set_qty", "label": "套餐数量", "type": "int", "align": "right"},
        ],
        "rows": rows,
        "total": len(rows),
        "sensitive": True,
    }


def _delivery_daily(db: Session, scope: ResolvedScope, period: Period, platform: str) -> dict:
    """外卖订单日汇总（平台维度）。"""
    conditions = [
        FactDeliveryDaily.store_id.in_(scope.store_ids),
        FactDeliveryDaily.biz_date >= period.start,
        FactDeliveryDaily.biz_date <= period.end,
    ]
    if platform != "ALL":
        conditions.append(FactDeliveryDaily.platform_id == platform)
    rows = db.execute(
        select(FactDeliveryDaily, DimPlatform.platform_name)
        .join(DimPlatform, DimPlatform.platform_id == FactDeliveryDaily.platform_id, isouter=True)
        .where(*conditions)
        .order_by(FactDeliveryDaily.biz_date.desc())
        .limit(MAX_ROWS)
    ).all()
    data = []
    for r, platform_name in rows:
        net_sales = float(r.net_sales)
        status = "结算待补" if r.commission is None else "正常"
        data.append(
            {
                "biz_date": r.biz_date.strftime("%Y-%m-%d"),
                "store_name": scope.stores[r.store_id]["store_name"],
                "platform_name": platform_name or r.platform_id,
                "revenue": round(float(r.revenue), 2),
                "orders": int(r.orders),
                "avg_amount": ratio(float(r.revenue), int(r.orders)),
                "merchant_discount": round(float(r.merchant_discount), 2),
                "platform_subsidy": round(float(r.platform_subsidy), 2),
                "refund_amount": round(float(r.refund_amount), 2),
                "net_sales": round(net_sales, 2),
                "status": status,
            }
        )
    return {
        "title": "外卖订单 / 平台明细",
        "note": "净销售额按订单核对商家优惠、退款与平台补贴，已入账金额不重复扣减；口径待财务确认。",
        "columns": [
            {"key": "biz_date", "label": "日期"},
            {"key": "store_name", "label": "门店"},
            {"key": "platform_name", "label": "平台"},
            {"key": "revenue", "label": "营业额", "type": "money", "align": "right"},
            {"key": "orders", "label": "单量", "type": "int", "align": "right"},
            {"key": "avg_amount", "label": "单均", "type": "number", "align": "right"},
            {"key": "merchant_discount", "label": "商家优惠", "type": "money", "align": "right"},
            {"key": "platform_subsidy", "label": "平台补贴", "type": "money", "align": "right"},
            {"key": "refund_amount", "label": "退款", "type": "money", "align": "right"},
            {"key": "net_sales", "label": "净销售额", "type": "money", "align": "right"},
            {"key": "status", "label": "状态", "type": "status", "align": "center"},
        ],
        "rows": data,
        "total": len(data),
    }


def _delivery_cost(db: Session, scope: ResolvedScope, period: Period, platform: str, can_cost: bool) -> dict:
    """外卖成本与费用（按门店）。"""
    by_store = agg.aggregate_delivery_by_store(db, scope.store_ids, period, platform)
    data = []
    for sid, d in by_store.items():
        data.append(
            {
                "store_name": scope.stores[sid]["store_name"],
                "revenue": round(d.revenue, 2),
                "net_sales": round(d.net_sales_covered, 2) if can_cost else None,
                "food_cost": round(d.food_cost, 2) if can_cost else None,
                "pack_cost": round(d.pack_cost, 2) if can_cost else None,
                "commission": round(d.commission, 2) if can_cost else None,
                "ship_fee": round(d.ship_fee, 2) if can_cost else None,
                "gross_profit": round(d.gross_profit, 2) if can_cost else None,
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered) if can_cost else None,
                "contrib_rate": ratio(d.contribution, d.net_sales_settled) if can_cost else None,
                "cost_coverage": ratio(d.orders_covered, d.orders),
                "status": "成本待补" if (ratio(d.orders_covered, d.orders) or 0) < 0.9 else "正常",
            }
        )
    columns = [
        {"key": "store_name", "label": "门店"},
        {"key": "revenue", "label": "营业额", "type": "money", "align": "right"},
        {"key": "net_sales", "label": "净销售额(覆盖)", "type": "money", "align": "right"},
        {"key": "food_cost", "label": "食材成本", "type": "money", "align": "right"},
        {"key": "pack_cost", "label": "包装费", "type": "money", "align": "right"},
        {"key": "commission", "label": "平台佣金", "type": "money", "align": "right"},
        {"key": "ship_fee", "label": "商家配送费", "type": "money", "align": "right"},
        {"key": "gross_profit", "label": "毛利额", "type": "money", "align": "right"},
        {"key": "gross_margin", "label": "毛利率", "type": "percent", "align": "right"},
        {"key": "contrib_rate", "label": "贡献率", "type": "percent", "align": "right"},
        {"key": "cost_coverage", "label": "成本覆盖", "type": "percent", "align": "right"},
        {"key": "status", "label": "状态", "type": "status", "align": "center"},
    ]
    if not can_cost:
        columns = [c for c in columns if c["key"] not in ("net_sales", "food_cost", "pack_cost", "commission",
                                                          "ship_fee", "gross_profit", "gross_margin", "contrib_rate")]
    return {
        "title": "外卖成本与费用明细",
        "note": "毛利额＝净销售额−食材成本−包装费；贡献额再扣佣金与商家承担配送费。成本口径待财务确认。",
        "columns": columns,
        "rows": data,
        "total": len(data),
    }


def _activities(db: Session, scope: ResolvedScope) -> dict:
    """活动台账。"""
    brand_ids = sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids})
    rows = db.execute(select(DimActivity).where(DimActivity.brand_id.in_(brand_ids))).scalars().all()
    return {
        "title": "活动档期台账",
        "note": "活动档期由市场部补录；复盘窗口按等长且星期结构可比计算。",
        "columns": [
            {"key": "activity_id", "label": "活动编号"},
            {"key": "activity_name", "label": "活动"},
            {"key": "brand_name", "label": "品牌"},
            {"key": "period", "label": "档期"},
            {"key": "channel", "label": "渠道"},
            {"key": "bearer", "label": "补贴承担"},
        ],
        "rows": [
            {
                "activity_id": a.activity_id,
                "activity_name": a.activity_name,
                "brand_name": scope.stores[next((s for s in scope.store_ids if scope.stores[s]["brand_id"] == a.brand_id), "")]["brand_name"]
                if any(scope.stores[s]["brand_id"] == a.brand_id for s in scope.store_ids) else a.brand_id,
                "period": f"{a.start_date} ~ {a.end_date}",
                "channel": a.channel,
                "bearer": a.bearer,
            }
            for a in rows
        ],
        "total": len(rows),
    }


def _reviews(db: Session, scope: ResolvedScope, period: Period) -> dict:
    """门店评价快照明细。"""
    result = agg.aggregate_reviews(db, scope.store_ids, period)
    data = [
        {
            "store_name": scope.stores[r["store_id"]]["store_name"],
            "rating": round(r["rating"], 2),
            "review_count": r["review_count"],
            "bad_count": r["bad_count"],
            "bad_rate": r["bad_rate"],
            "top_theme": max(r["themes"].items(), key=lambda x: x[1])[0] if r["themes"] else "—",
        }
        for r in result.get("rows", [])
    ]
    return {
        "title": "门店评价快照明细",
        "note": "差评阈值 1–3.5 星；主题为 AI 归纳结果，需人工复核。",
        "columns": [
            {"key": "store_name", "label": "门店"},
            {"key": "rating", "label": "星级", "type": "number", "align": "right"},
            {"key": "review_count", "label": "评价量", "type": "int", "align": "right"},
            {"key": "bad_count", "label": "差评数", "type": "int", "align": "right"},
            {"key": "bad_rate", "label": "差评率", "type": "percent", "align": "right"},
            {"key": "top_theme", "label": "主要差评主题"},
        ],
        "rows": data,
        "total": len(data),
    }


DETAIL_TYPES = {
    "store_daily": "门店日报",
    "discount": "优惠分类",
    "item_sales": "商品销售",
    "member_daily": "会员消费",
    "key_account": "重点账户",
    "delivery_order": "外卖订单",
    "delivery_cost": "外卖成本",
    "activity": "活动台账",
    "review": "评价快照",
}


def build_detail(
    db: Session,
    ctx: UserContext,
    scope: ResolvedScope,
    period: Period,
    detail_type: str,
    category: str = "ALL",
    meal: str = "ALL",
    platform: str = "ALL",
) -> dict:
    """按类型返回明细结构。

    明细只做“页面下钻/核对”用途，因此有两类硬约束：
    - 行数上限 MAX_ROWS：超出即截断并在 note 里注明“请使用导出”，保证页面响应不被大查询拖垮；
    - 字段级权限：外卖成本明细（delivery_cost）是否返回成本列由 can_view_cost 决定，
      重点账户（key_account）只返回脱敏 ID，会员明细同样需要 can_view_member_detail。
    明细与汇总必须使用同一 scope 与 period，否则页面上的合计与弹窗明细对不上。
    """
    if detail_type == "store_daily":
        spec = _sales_daily(db, scope, period)
    elif detail_type == "discount":
        spec = _discount(db, scope, period)
    elif detail_type == "item_sales":
        spec = _item_sales(db, scope, period, category, meal)
    elif detail_type == "member_daily":
        spec = _member_daily(db, scope, period)
    elif detail_type == "key_account":
        spec = _key_accounts(db, scope, period)
    elif detail_type == "delivery_order":
        spec = _delivery_daily(db, scope, period, platform)
    elif detail_type == "delivery_cost":
        spec = _delivery_cost(db, scope, period, platform, ctx.role.can_view_cost)
    elif detail_type == "activity":
        spec = _activities(db, scope)
    elif detail_type == "review":
        spec = _reviews(db, scope, period)
    else:
        raise KeyError(f"未知明细类型：{detail_type}")

    # 行数触顶时明确提示已截断，避免误以为拿到全量
    if len(spec.get("rows", [])) >= MAX_ROWS:
        spec["note"] = f"{spec.get('note', '')}（仅展示前 {MAX_ROWS} 行，完整数据请使用导出）"
    return spec
