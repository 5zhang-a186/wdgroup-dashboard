"""报表编排：把聚合结果组装成各页面所需的响应结构。

约定：
- 所有比率都在这里由“聚合后的分子/分母”算出，前端不再二次计算。
- 每个响应都带 meta：期间、范围、可比门店、更新时间、状态标记、权限能力位。
- 金额按元返回，比率按小数返回（前端展示为百分数）。
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import UserContext
from app.models.app_meta import MetaAnomaly, MetaDataFreshness
from app.models.dim import DimActivity
from app.models.fact import FactDeliveryDaily, FactMemberDaily, FactMemberTxnDaily
from app.services import aggregation as agg
from app.services.common import Period, data_cutoff, delta_pp, growth, month_end, months_between, ratio, shift_month
from app.services.scope_service import ResolvedScope

METRIC_VERSION = "v1.0"


# ---------------------------------------------------------------- 公共片段


def build_meta(
    db: Session,
    ctx: UserContext,
    period: Period,
    scope: ResolvedScope,
    extra: dict | None = None,
) -> dict:
    """统一响应 meta。

    除期间与范围外，还固化三项信息，供前端与导出文件在页面上声明“这个数字是怎么来的”：
    - metric_version：口径版本号；口径调整时递增，历史截图/导出据此可追溯到当时的口径；
    - data_updated_at：数据域最新 ETL 时间，而非请求时间，避免把“刚查询”误当成“刚更新”；
    - capabilities：当前角色的能力位，前端据此隐藏成本列/会员明细/明细导出入口。
    注意 capabilities 只控制展示，真正的越权拦截仍在各接口内部校验，不能只依赖前端隐藏。
    """
    latest = db.execute(select(func.max(MetaDataFreshness.etl_time))).scalar_one_or_none()
    meta = {
        "period": period.text,
        "period_label": period.label,
        "scope": {
            "brand": scope.brand,
            "region": scope.region,
            "store": scope.store,
            "store_count": len(scope.store_ids),
            "text": scope.text,
            "restricted": scope.restricted,
        },
        "metric_version": METRIC_VERSION,
        "data_updated_at": latest.strftime("%Y-%m-%d %H:%M") if latest else None,
        "role": {"id": ctx.role.role_id, "name": ctx.role.role_name},
        "capabilities": {
            "view_cost": ctx.role.can_view_cost,
            "view_member_detail": ctx.role.can_view_member_detail,
            "export_detail": ctx.role.can_export_detail,
        },
    }
    if extra:
        meta.update(extra)
    return meta


def list_freshness(db: Session) -> list[dict]:
    """数据新鲜度列表（按数据域）。"""
    rows = db.execute(select(MetaDataFreshness).order_by(MetaDataFreshness.data_domain)).scalars().all()
    return [
        {
            "domain": r.data_domain,
            "domain_name": r.domain_name,
            "latest_biz_date": r.latest_biz_date.strftime("%Y-%m-%d") if r.latest_biz_date else None,
            "etl_time": r.etl_time.strftime("%Y-%m-%d %H:%M") if r.etl_time else None,
            "note": r.note,
        }
        for r in rows
    ]


def status_flags(
    db: Session, scope: ResolvedScope, period: Period, delivery: agg.DeliveryAgg
) -> dict:
    """五类状态中的可计算项：不适用、待补（成本/结算）。

    missing_days 目前固定返回 0：营业日表的缺失天数已在 aggregate_sales 中按门店统计，
    此处保留字段是为了让前端的五类状态结构稳定，后续若要按数据域汇总缺失天数可在此填充。
    """
    info = agg.check_delivery_status(db, scope.store_ids, scope.stores, period)
    return {
        "not_applicable_stores": [
            {"store_id": sid, "store_name": scope.stores[sid]["store_name"]} for sid in info["not_applicable"]
        ],
        "pending_cost_stores": [
            {"store_id": sid, "store_name": scope.stores[sid]["store_name"]} for sid in info["pending_cost"]
        ],
        "pending_settle_stores": [
            {"store_id": sid, "store_name": scope.stores[sid]["store_name"]} for sid in info["pending_settle"]
        ],
        "cost_coverage": ratio(delivery.orders_covered, delivery.orders),
        "missing_days": 0,
    }


def list_anomalies(db: Session, scope: ResolvedScope, period: Period) -> list[dict]:
    """异常与状态清单（缺失/待补/拆分不一致/闭店）。"""
    if not scope.store_ids:
        return []
    rows = db.execute(
        select(MetaAnomaly).where(
            MetaAnomaly.store_id.in_(scope.store_ids),
            (MetaAnomaly.biz_date.is_(None))
            | ((MetaAnomaly.biz_date >= period.start) & (MetaAnomaly.biz_date <= period.end)),
        )
    ).scalars().all()
    return [
        {
            "date": r.biz_date.strftime("%Y-%m-%d") if r.biz_date else "本期",
            "store_id": r.store_id,
            "store_name": scope.stores.get(r.store_id, {}).get("store_name", r.store_id),
            "type": r.anomaly_type,
            "level": r.level,
            "detail": r.detail,
        }
        for r in rows
    ]


def _kpi(label: str, value, unit: str = "", yoy=None, mom=None, pp: bool = False, note: str = "", status: str = "") -> dict:
    """构造一个 KPI 卡片数据。"""
    return {
        "label": label,
        "value": value,
        "unit": unit,
        "yoy": yoy,
        "mom": mom,
        "is_pp": pp,
        "note": note,
        "status": status,
    }


# ---------------------------------------------------------------- 门店排行 / 门店表


def store_ranking(
    db: Session, scope: ResolvedScope, period: Period, with_budget: bool = False
) -> list[dict]:
    """门店排行与同比环比。比率由门店自身分子分母重算。"""
    cur = agg.aggregate_sales_by_store(db, scope.store_ids, period)
    prev = agg.aggregate_sales_by_store(db, scope.store_ids, period.previous())
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    prior_year = agg.aggregate_sales_by_store(db, compare["comparable"], compare["prior"])
    comparable_ids = set(compare["comparable"])
    budget = agg.aggregate_budget(db, scope.store_ids, period) if with_budget else None
    store_budget = {}
    if with_budget:
        # 门店级预算：逐店折算，避免用集团预算平均值代替
        for sid in scope.store_ids:
            store_budget[sid] = agg.aggregate_budget(db, [sid], period)["budget"]

    rows = []
    for sid in scope.store_ids:
        s = scope.stores[sid]
        c = cur.get(sid)
        p = prev.get(sid)
        y = prior_year.get(sid)
        if c is None:
            # 停用/闭店门店（商户中心禁用，无事实数据）单列一行：排行里保持可见并标“闭店”，
            # 而不是静默消失——否则读者会以为门店清单少了几家；数值一律 0，不参与合计与同比。
            # 覆盖“期间内无事实数据 + 档案 status=closed”的全部情形（如闭店日期早于数据起点）
            if s.get("status") == "closed":
                rows.append({
                    "store_id": sid, "store_name": s["store_name"],
                    "brand_id": s["brand_id"], "brand_name": s["brand_name"],
                    "region_id": s["region_id"], "region_name": s["region_name"],
                    "net_amount": 0.0, "gross_amount": 0.0, "discount_amount": 0.0,
                    "guest_count": 0, "order_count": 0, "ticket": None, "disc_rate": None,
                    "yoy": None, "mom": None, "comparable": False, "status": "闭店",
                })
            continue
        row = {
            "store_id": sid,
            "store_name": s["store_name"],
            "brand_id": s["brand_id"],
            "brand_name": s["brand_name"],
            "region_id": s["region_id"],
            "region_name": s["region_name"],
            "net_amount": round(c.net, 2),
            "gross_amount": round(c.gross, 2),
            "discount_amount": round(c.discount, 2),
            "guest_count": c.guests,
            "order_count": c.orders,
            "ticket": ratio(c.net, c.guests),
            "disc_rate": ratio(c.discount, c.gross),
            "yoy": None,
            "mom": growth(c.net, p.net if p else None),
            "comparable": sid in comparable_ids,
            "status": _store_status(scope.stores[sid], c.net),
        }
        if sid in comparable_ids and y is not None:
            row["yoy"] = growth(c.net, y.net)
        if with_budget:
            b = store_budget.get(sid) or 0
            row["budget"] = b
            row["budget_rate"] = ratio(c.net, b) if b else None
        rows.append(row)

    rows.sort(key=lambda x: x["net_amount"], reverse=True)
    for index, row in enumerate(rows, start=1):
        row["rank"] = index
    return rows


def _store_status(store: dict, net: float) -> str:
    """门店状态文案。

    优先看门店档案 status：商户中心“禁用/闭店”的门店在看板统一标“闭店”，
    即使所选期间早于闭店日期（期间内可能有历史流水），也提示该店已不再经营，
    避免读者拿停用门店的历史数据做当前判断。
    """
    if store.get("status") == "closed" or (store["close_date"] and store["close_date"] < date.today()):
        return "闭店"
    if net <= 0:
        return "无数据"
    if not store["delivery_enabled"]:
        return "外卖不适用"
    if store["cost_coverage"] < 0.9:
        return "成本待补"
    return "正常"


# ---------------------------------------------------------------- 首页


def overview(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope) -> dict:
    """首页经营总览。"""
    cur = agg.aggregate_sales(db, scope.store_ids, period)
    prev = agg.aggregate_sales(db, scope.store_ids, period.previous())
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    comp_cur = agg.aggregate_sales(db, compare["comparable"], period)
    comp_prev = agg.aggregate_sales(db, compare["comparable"], compare["prior"])

    member_cur = agg.aggregate_member(db, scope.store_ids, period)
    member_prev = agg.aggregate_member(db, scope.store_ids, period.previous())
    member_comp_cur = agg.aggregate_member(db, compare["comparable"], period)
    member_comp_prev = agg.aggregate_member(db, compare["comparable"], compare["prior"])

    delivery = agg.aggregate_delivery(db, scope.store_ids, period)
    delivery_prev = agg.aggregate_delivery(db, scope.store_ids, period.previous())
    delivery_comp_cur = agg.aggregate_delivery(db, compare["comparable"], period)
    delivery_comp_prev = agg.aggregate_delivery(db, compare["comparable"], compare["prior"])

    def share(d: agg.DeliveryAgg, sales_net: float) -> float | None:
        return ratio(d.revenue, sales_net + d.revenue)

    ticket_cur, ticket_prev = ratio(cur.net, cur.guests), ratio(prev.net, prev.guests)
    ticket_comp_cur, ticket_comp_prev = ratio(comp_cur.net, comp_cur.guests), ratio(comp_prev.net, comp_prev.guests)
    disc_cur, disc_prev = ratio(cur.discount, cur.gross), ratio(prev.discount, prev.gross)
    disc_comp_cur, disc_comp_prev = ratio(comp_cur.discount, comp_cur.gross), ratio(comp_prev.discount, comp_prev.gross)

    kpis = [
        _kpi("实收", round(cur.net, 2), "元", growth(comp_cur.net, comp_prev.net), growth(cur.net, prev.net)),
        _kpi("客流", cur.guests, "人次", growth(comp_cur.guests, comp_prev.guests), growth(cur.guests, prev.guests)),
        _kpi(
            "人均消费", round(ticket_cur, 2) if ticket_cur else None, "元",
            growth(ticket_comp_cur, ticket_comp_prev),
            growth(ticket_cur, ticket_prev),
        ),
        _kpi(
            "折扣率", disc_cur, "%", (disc_comp_cur - disc_comp_prev) if disc_comp_cur and disc_comp_prev else None,
            (disc_cur - disc_prev) if disc_cur and disc_prev else None, pp=True,
        ),
        _kpi(
            "新增会员", member_cur.new_members, "人",
            growth(member_comp_cur.new_members, member_comp_prev.new_members),
            growth(member_cur.new_members, member_prev.new_members),
        ),
        _kpi(
            "外卖营收占比", share(delivery, cur.net), "%",
            (share(delivery_comp_cur, comp_cur.net) - share(delivery_comp_prev, comp_prev.net))
            if share(delivery_comp_cur, comp_cur.net) is not None and share(delivery_comp_prev, comp_prev.net) is not None else None,
            (share(delivery, cur.net) - share(delivery_prev, prev.net))
            if share(delivery, cur.net) is not None and share(delivery_prev, prev.net) is not None else None,
            pp=True,
            note="分母＝堂食实收＋外卖营业额",
            status="not_applicable" if delivery.revenue == 0 else "",
        ),
    ]

    # 品牌对比
    brands = []
    brand_ids = sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids})
    for bid in brand_ids:
        ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == bid]
        b_cur = agg.aggregate_sales(db, ids, period)
        b_prev = agg.aggregate_sales(db, ids, period.previous())
        b_del = agg.aggregate_delivery(db, ids, period)
        brands.append(
            {
                "brand_id": bid,
                "brand_name": scope.stores[ids[0]]["brand_name"],
                "color": scope.stores[ids[0]]["brand_color"],
                "net_amount": round(b_cur.net, 2),
                "mom": growth(b_cur.net, b_prev.net),
                "guest_count": b_cur.guests,
                "ticket": ratio(b_cur.net, b_cur.guests),
                "delivery_share": share(b_del, b_cur.net),
            }
        )
    brands.sort(key=lambda x: x["net_amount"], reverse=True)

    flags = status_flags(db, scope, period, delivery)
    flags["missing_days"] = cur.missing_days

    return {
        "kpi": kpis,
        "trend": cur.daily,
        "brands": brands,
        "ranking": store_ranking(db, scope, period)[:10],
        "comparable": {
            "count": len(compare["comparable"]),
            "excluded_count": len(compare["excluded"]),
            "excluded": compare["excluded"],
            "prior_period": compare["prior"].text,
        },
        "freshness": list_freshness(db),
        "anomalies": list_anomalies(db, scope, period),
        "status_flags": flags,
        "meta": build_meta(db, ctx, period, scope),
    }


# ---------------------------------------------------------------- 经营与折扣


def sales(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope) -> dict:
    """经营与折扣页。"""
    cur = agg.aggregate_sales(db, scope.store_ids, period)
    prev = agg.aggregate_sales(db, scope.store_ids, period.previous())
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    comp_cur = agg.aggregate_sales(db, compare["comparable"], period)
    comp_prev = agg.aggregate_sales(db, compare["comparable"], compare["prior"])
    budget = agg.aggregate_budget(db, scope.store_ids, period)

    comp_rate = ratio(cur.net, budget["budget"]) if budget["budget"] else None
    gap = round(budget["budget"] - cur.net, 2) if budget["budget"] else None
    remain_days = max(0, budget["total_days"] - budget["elapsed_days"])
    daily_target = round(gap / remain_days, 2) if gap is not None and remain_days > 0 else None

    kpis = [
        _kpi("实收", round(cur.net, 2), "元", growth(comp_cur.net, comp_prev.net), growth(cur.net, prev.net)),
        _kpi("流水（应收）", round(cur.gross, 2), "元", growth(comp_cur.gross, comp_prev.gross), growth(cur.gross, prev.gross)),
        _kpi("优惠金额", round(cur.discount, 2), "元", growth(comp_cur.discount, comp_prev.discount), growth(cur.discount, prev.discount)),
        _kpi(
            "折扣率", ratio(cur.discount, cur.gross), "%",
            (ratio(comp_cur.discount, comp_cur.gross) or 0) - (ratio(comp_prev.discount, comp_prev.gross) or 0),
            (ratio(cur.discount, cur.gross) or 0) - (ratio(prev.discount, prev.gross) or 0), pp=True,
        ),
        _kpi("预算完成率", comp_rate, "%", None, None, note=f"时间进度 {round((budget['progress'] or 0) * 100, 1)}%"),
        _kpi("预算缺口", gap, "元", None, None, note="已超预算" if gap is not None and gap < 0 else "距预算"),
        _kpi("剩余日均目标", daily_target, "元", None, None, note=f"剩余 {remain_days} 天"),
        _kpi("时间进度", budget["progress"], "%", None, None, note="按自然日计算"),
    ]

    # 折扣结构（按分类）
    categories = agg.aggregate_discount_categories(db, scope.store_ids, period)
    discount_total = sum(categories.values()) or 1

    # 品牌级折扣结构（堆叠柱）
    brand_mix = []
    brand_ids = sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids})
    for bid in brand_ids:
        ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == bid]
        mix = agg.aggregate_discount_categories(db, ids, period)
        brand_mix.append(
            {
                "brand_id": bid,
                "brand_name": scope.stores[ids[0]]["brand_name"],
                "mix": mix,
            }
        )

    return {
        "kpi": kpis,
        "trend": cur.daily,
        "budget": {**budget, "gap": gap, "remain_days": remain_days, "daily_target": daily_target, "completion": comp_rate},
        "discount_mix": [
            {"category": k, "amount": round(v, 2), "share": ratio(v, discount_total)}
            for k, v in categories.items()
        ],
        "brand_discount_mix": brand_mix,
        "stores": store_ranking(db, scope, period, with_budget=True),
        "comparable": {"count": len(compare["comparable"]), "excluded": compare["excluded"]},
        "meta": build_meta(db, ctx, period, scope),
    }


# ---------------------------------------------------------------- 菜品与套餐


def items(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope, category: str, meal: str) -> dict:
    """菜品与套餐页。"""
    rows = agg.aggregate_items(db, scope.store_ids, period, category, meal)
    total_amount = sum(r["amount"] for r in rows)
    set_amount = sum(r["amount"] for r in rows if r["item_type"] == "set")

    # 拉蒂娜豪华套餐调价前后对比：两个等长自然月窗口
    latina_ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == "LATINA"]
    price_compare = None
    if latina_ids:
        before = Period(date(2026, 10, 1), date(2026, 10, 31), "调价前")
        after = Period(date(2026, 11, 1), date(2026, 11, 30), "调价后")
        before_rows = agg.aggregate_items(db, latina_ids, before, "豪华", "ALL")
        after_rows = agg.aggregate_items(db, latina_ids, after, "豪华", "ALL")
        before_qty = sum(r["qty"] for r in before_rows)
        after_qty = sum(r["qty"] for r in after_rows)
        before_amt = sum(r["amount"] for r in before_rows)
        after_amt = sum(r["amount"] for r in after_rows)
        price_compare = {
            "before_period": before.text,
            "after_period": after.text,
            "before_qty": before_qty,
            "after_qty": after_qty,
            "before_amount": round(before_amt, 2),
            "after_amount": round(after_amt, 2),
            "before_price": ratio(before_amt, before_qty),
            "after_price": ratio(after_amt, after_qty),
            "qty_change": growth(after_qty, before_qty),
            "amount_change": growth(after_amt, before_amt),
            "note": "等长自然月窗口，未剔除季节因素",
        }

    return {
        "kpi": [
            _kpi("菜品销售额", round(total_amount, 2), "元", note="按商品拆分，不含平台费"),
            _kpi("销量", sum(r["qty"] for r in rows), "份"),
            _kpi("在售 SKU", len(rows), "个"),
            _kpi("套餐销售额占比", ratio(set_amount, total_amount), "%", note="拉蒂娜套餐分传统/经典/豪华/甄选"),
        ],
        "rows": rows,
        "price_compare": price_compare,
        "meta": build_meta(db, ctx, period, scope),
    }


# ---------------------------------------------------------------- 会员


def members(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope) -> dict:
    """会员页。"""
    cur = agg.aggregate_member(db, scope.store_ids, period)
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    comp_cur = agg.aggregate_member(db, compare["comparable"], period)
    comp_prev = agg.aggregate_member(db, compare["comparable"], compare["prior"])
    key = agg.aggregate_key_accounts(db, scope.store_ids, period)

    # 等级结构：来自会员消费明细（个人粒度），仅用于占比展示。
    # 注意口径边界：个人明细是“日”粒度（种子数据的真实会员按天落账），但人工导入的等级结构
    # 是“月”粒度（落在当月最后一天）。若严格按 period.end 截断，选“本月”时当月最后一天的数据
    # （例如 12-31 的月汇总）会被排除掉，导入后等级结构仍显示为空。因此这里按“区间覆盖到的月份”
    # 取到当月最后一天，与会员趋势/公众号净增的“月锚点”口径保持一致；日粒度数据不受影响
    # （它落在区间内的日期都在该月份范围内，仍会被计入）。
    level_end = month_end(period.end.strftime("%Y-%m"))
    level_rows = db.execute(
        select(FactMemberTxnDaily.level, func.coalesce(func.sum(FactMemberTxnDaily.txn_amount), 0))
        .where(
            FactMemberTxnDaily.store_id.in_(scope.store_ids),
            FactMemberTxnDaily.biz_date >= period.start,
            FactMemberTxnDaily.biz_date <= level_end,
        )
        .group_by(FactMemberTxnDaily.level)
    ).all()
    level_total = sum(float(r[1]) for r in level_rows)
    levels = [
        {"level": r[0], "amount": round(float(r[1]), 2), "share": ratio(float(r[1]), level_total)}
        for r in level_rows
    ]

    # 近 12 个月新增会员趋势
    trend = []
    month_cursor = shift_month(period.end.strftime("%Y-%m"), -11)
    for _ in range(12):
        m_start = date(int(month_cursor[:4]), int(month_cursor[5:7]), 1)
        last_day = calendar.monthrange(int(month_cursor[:4]), int(month_cursor[5:7]))[1]
        m_end = date(int(month_cursor[:4]), int(month_cursor[5:7]), last_day)
        m_period = Period(m_start, min(m_end, data_cutoff()))
        m_agg = agg.aggregate_member(db, scope.store_ids, m_period)
        trend.append({"month": month_cursor, "new_members": m_agg.new_members, "active_members": m_agg.active_members})
        month_cursor = shift_month(month_cursor, 1)

    can_detail = ctx.role.can_view_member_detail
    return {
        "kpi": [
            _kpi("新增会员", cur.new_members, "人", growth(comp_cur.new_members, comp_prev.new_members)),
            _kpi("活跃会员", cur.active_members, "人"),
            _kpi("复购会员", cur.repeat_members, "人"),
            _kpi("会员消费金额", round(cur.txn_amount, 2), "元"),
            _kpi("储值金额", round(cur.stored_amount, 2), "元"),
            _kpi("重点账户消费占比", ratio(key["total"], cur.txn_amount), "%", status="" if can_detail else "restricted"),
        ],
        "levels": levels,
        "trend": trend,
        "key_accounts": {
            "total": round(key["total"], 2),
            "count": len(key["rows"]),
            "share": ratio(key["total"], cur.txn_amount),
            "detail_visible": can_detail,
            "rows": key["rows"] if can_detail else [],
        },
        "meta": build_meta(db, ctx, period, scope),
    }


# ---------------------------------------------------------------- 外卖与毛利


def delivery(
    db: Session, ctx: UserContext, period: Period, scope: ResolvedScope, platform: str
) -> dict:
    """外卖与毛利页。"""
    cur = agg.aggregate_delivery(db, scope.store_ids, period, platform)
    prev = agg.aggregate_delivery(db, scope.store_ids, period.previous(), platform)
    sales_cur = agg.aggregate_sales(db, scope.store_ids, period)
    sales_prev = agg.aggregate_sales(db, scope.store_ids, period.previous())
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    comp_del_cur = agg.aggregate_delivery(db, compare["comparable"], period, platform)
    comp_del_prev = agg.aggregate_delivery(db, compare["comparable"], compare["prior"], platform)
    comp_sales_cur = agg.aggregate_sales(db, compare["comparable"], period)
    comp_sales_prev = agg.aggregate_sales(db, compare["comparable"], compare["prior"])

    can_cost = ctx.role.can_view_cost
    coverage = ratio(cur.orders_covered, cur.orders)
    gross_margin = ratio(cur.gross_profit, cur.net_sales_covered)
    contrib_rate = ratio(cur.contribution, cur.net_sales_settled)

    # 比率/占比类指标的同比环比：口径与总览页一致，均按“百分点差(pp)”而非增长率。
    # 分子分母各自取可比门店口径，保证与绝对量指标的同比口径同源。
    comp_share_cur = ratio(comp_del_cur.revenue, comp_sales_cur.net + comp_del_cur.revenue)
    comp_share_prev = ratio(comp_del_prev.revenue, comp_sales_prev.net + comp_del_prev.revenue)
    comp_share_now = ratio(cur.revenue, sales_cur.net + cur.revenue)
    comp_share_last = ratio(prev.revenue, sales_prev.net + prev.revenue)

    def avg(a: float, orders: int) -> float | None:
        return ratio(a, orders)

    biz_avg_cur, biz_avg_prev = avg(cur.revenue, cur.orders), avg(prev.revenue, prev.orders)
    biz_avg_comp_cur, biz_avg_comp_prev = (
        avg(comp_del_cur.revenue, comp_del_cur.orders),
        avg(comp_del_prev.revenue, comp_del_prev.orders),
    )

    gross_margin_comp_cur = ratio(comp_del_cur.gross_profit, comp_del_cur.net_sales_covered)
    gross_margin_comp_prev = ratio(comp_del_prev.gross_profit, comp_del_prev.net_sales_covered)
    gross_margin_prev = ratio(prev.gross_profit, prev.net_sales_covered)
    contrib_comp_cur = ratio(comp_del_cur.contribution, comp_del_cur.net_sales_settled)
    contrib_comp_prev = ratio(comp_del_prev.contribution, comp_del_prev.net_sales_settled)
    contrib_prev = ratio(prev.contribution, prev.net_sales_settled)
    coverage_comp_cur = ratio(comp_del_cur.orders_covered, comp_del_cur.orders)
    coverage_comp_prev = ratio(comp_del_prev.orders_covered, comp_del_prev.orders)
    coverage_prev = ratio(prev.orders_covered, prev.orders)

    kpis = [
        _kpi("外卖营业额", round(cur.revenue, 2), "元", growth(comp_del_cur.revenue, comp_del_prev.revenue), growth(cur.revenue, prev.revenue),
             status="not_applicable" if cur.revenue == 0 else ""),
        _kpi("有效单量", cur.orders, "单", growth(comp_del_cur.orders, comp_del_prev.orders), growth(cur.orders, prev.orders)),
        # 单均金额是“元/单”的均值金额而非比率，同比环比用增长率(%)，不能用百分点差
        _kpi("单均金额", avg(cur.revenue, cur.orders), "元",
             growth(biz_avg_comp_cur, biz_avg_comp_prev), growth(biz_avg_cur, biz_avg_prev)),
        _kpi("外卖营收占比", ratio(cur.revenue, sales_cur.net + cur.revenue), "%",
             delta_pp(comp_share_cur, comp_share_prev), delta_pp(comp_share_now, comp_share_last), pp=True,
             note="分母＝堂食实收＋外卖营业额",
             status="not_applicable" if cur.revenue == 0 else ""),
        _kpi("净销售额", round(cur.net_sales, 2), "元", note="口径待财务确认", status="pending_finance"),
        _kpi("毛利率", gross_margin if can_cost else None, "%",
             delta_pp(gross_margin_comp_cur, gross_margin_comp_prev) if can_cost else None,
             delta_pp(gross_margin, gross_margin_prev) if can_cost else None, pp=True,
             note="按已取得成本的订单口径", status="" if can_cost else "restricted"),
        _kpi("扣费后贡献率", contrib_rate if can_cost else None, "%",
             delta_pp(contrib_comp_cur, contrib_comp_prev) if can_cost else None,
             delta_pp(contrib_rate, contrib_prev) if can_cost else None, pp=True,
             note="按已结算订单口径", status="" if can_cost else "restricted"),
        _kpi("成本覆盖率", coverage, "%",
             delta_pp(coverage_comp_cur, coverage_comp_prev),
             delta_pp(coverage, coverage_prev), pp=True,
             note="低于该值毛利率需标注待补"),
    ]

    platform_rows = []
    by_platform = agg.aggregate_delivery_by_platform(db, scope.store_ids, period, platform)
    platforms = agg.load_platforms(db)
    for pid, d in by_platform.items():
        platform_rows.append(
            {
                "platform_id": pid,
                "platform_name": platforms.get(pid, {}).get("platform_name", pid),
                "revenue": round(d.revenue, 2),
                "orders": d.orders,
                "avg_amount": ratio(d.revenue, d.orders),
                "commission": round(d.commission, 2) if can_cost else None,
                "ship_fee": round(d.ship_fee, 2) if can_cost else None,
                "net_sales": round(d.net_sales_covered, 2) if can_cost else None,
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered) if can_cost else None,
                "contrib_rate": ratio(d.contribution, d.net_sales_settled) if can_cost else None,
                "cost_coverage": ratio(d.orders_covered, d.orders),
            }
        )
    platform_rows.sort(key=lambda x: x["revenue"], reverse=True)

    # 门店外卖表现
    by_store = agg.aggregate_delivery_by_store(db, scope.store_ids, period, platform)
    store_rows = []
    for sid, d in by_store.items():
        s = scope.stores[sid]
        store_sales = agg.aggregate_sales(db, [sid], period)
        coverage_store = ratio(d.orders_covered, d.orders)
        status = "正常"
        if d.revenue == 0 or not s["delivery_enabled"]:
            status = "不适用"
        elif coverage_store is not None and coverage_store < 0.9:
            status = "成本待补"
        store_rows.append(
            {
                "store_id": sid,
                "store_name": s["store_name"],
                "brand_name": s["brand_name"],
                "revenue": round(d.revenue, 2),
                "orders": d.orders,
                "avg_amount": ratio(d.revenue, d.orders),
                "revenue_share": ratio(d.revenue, store_sales.net + d.revenue),
                "net_sales": round(d.net_sales_covered, 2) if can_cost else None,
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered) if can_cost else None,
                "contrib_rate": ratio(d.contribution, d.net_sales_settled) if can_cost else None,
                "cost_coverage": coverage_store,
                "status": status,
            }
        )
    store_rows.sort(key=lambda x: x["revenue"], reverse=True)

    # 成本构成（按品牌）
    cost_by_brand = []
    brand_ids = sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids})
    for bid in brand_ids:
        ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == bid]
        d = agg.aggregate_delivery(db, ids, period, platform)
        if d.revenue == 0:
            continue
        cost_by_brand.append(
            {
                "brand_id": bid,
                "brand_name": scope.stores[ids[0]]["brand_name"],
                "color": scope.stores[ids[0]]["brand_color"],
                "food_cost": round(d.food_cost, 2) if can_cost else None,
                "pack_cost": round(d.pack_cost, 2) if can_cost else None,
                "commission": round(d.commission, 2) if can_cost else None,
                "ship_fee": round(d.ship_fee, 2) if can_cost else None,
            }
        )

    # 近 6 个月毛利率与覆盖率趋势
    margin_trend = []
    month_cursor = shift_month(period.end.strftime("%Y-%m"), -5)
    cutoff = data_cutoff()
    for _ in range(6):
        m_start = date(int(month_cursor[:4]), int(month_cursor[5:7]), 1)
        last_day = calendar.monthrange(int(month_cursor[:4]), int(month_cursor[5:7]))[1]
        m_end = date(int(month_cursor[:4]), int(month_cursor[5:7]), last_day)
        m_period = Period(m_start, min(m_end, cutoff))
        d = agg.aggregate_delivery(db, scope.store_ids, m_period, platform)
        margin_trend.append(
            {
                "month": month_cursor,
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered) if can_cost else None,
                "contrib_rate": ratio(d.contribution, d.net_sales_settled) if can_cost else None,
                "cost_coverage": ratio(d.orders_covered, d.orders),
            }
        )
        month_cursor = shift_month(month_cursor, 1)

    flags = status_flags(db, scope, period, cur)
    return {
        "kpi": kpis,
        "platforms": platform_rows,
        "stores": store_rows,
        "cost_by_brand": cost_by_brand,
        "margin_trend": margin_trend,
        "status_flags": flags,
        "meta": build_meta(db, ctx, period, scope),
    }


# ---------------------------------------------------------------- 营销与口碑


def reviews(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope) -> dict:
    """营销与口碑页。"""
    review = agg.aggregate_reviews(db, scope.store_ids, period)
    brand_ids = sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids})

    # 公众号净增固定看“近 6 个月”（含截止日所在月），窗口锚定数据截止日而不是固定配置月：
    # 导入某个月份的公众号快照后，只要该月落在近 6 个月内就能看到变化；截止日随导入数据前移。
    cutoff_month = data_cutoff().strftime("%Y-%m")
    months = months_between(
        date(int(shift_month(cutoff_month, -5)[:4]), int(shift_month(cutoff_month, -5)[5:7]), 1),
        date(int(cutoff_month[:4]), int(cutoff_month[5:7]), 1),
    )
    wechat = agg.aggregate_wechat(db, brand_ids, months)

    # 活动效果：活动期 vs 之前等长且星期结构可比的窗口
    activity_rows = db.execute(
        select(DimActivity).where(DimActivity.brand_id.in_(brand_ids))
    ).scalars().all()
    activities = []
    for a in activity_rows:
        if a.start_date > period.end:
            continue
        eff_end = min(a.end_date, period.end)
        length = (eff_end - a.start_date).days + 1
        if length <= 0:
            continue
        during = Period(a.start_date, eff_end)
        before = Period(during.start - timedelta(days=length), during.start - timedelta(days=1))
        ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == a.brand_id]
        if not ids:
            continue
        d_now = agg.aggregate_sales(db, ids, during)
        d_before = agg.aggregate_sales(db, ids, before)
        activities.append(
            {
                "activity_id": a.activity_id,
                "activity_name": a.activity_name,
                "brand_name": scope.stores[ids[0]]["brand_name"],
                "period": f"{during.text}{'（截至今）' if eff_end != a.end_date else ''}",
                "before_period": before.text,
                "channel": a.channel,
                "bearer": a.bearer,
                "net_amount": round(d_now.net, 2),
                "net_change": growth(d_now.net, d_before.net),
                "guest_change": growth(d_now.guests, d_before.guests),
                "discount_change": growth(d_now.discount, d_before.discount),
            }
        )

    store_rows = []
    for row in review.get("rows", []):
        s = scope.stores[row["store_id"]]
        store_rows.append({**row, "store_name": s["store_name"], "brand_name": s["brand_name"]})
    store_rows.sort(key=lambda x: (x["rating"] or 0))

    themes = review.get("themes", {})
    theme_total = sum(themes.values()) or 1
    return {
        "kpi": [
            _kpi("在档活动", len(activities), "个"),
            _kpi("平均星级", review.get("rating"), "分", note=f"快照 {review.get('snapshot_date') or '—'}"),
            _kpi("差评率（1–3.5 星）", review.get("bad_rate"), "%", note=f"评价 {review.get('review_count', 0)} 条"),
            _kpi("差评条数", review.get("bad_count", 0), "条"),
            _kpi("累计收藏", review.get("collect_total", 0), note="取最新快照"),
            _kpi("累计打卡", review.get("checkin_total", 0), note="取最新快照"),
        ],
        "review": {
            "snapshot_date": review.get("snapshot_date"),
            "rating": review.get("rating"),
            "dims": {
                "服务": review.get("dim_service"),
                "环境": review.get("dim_env"),
                "口味": review.get("dim_taste"),
            },
            "bad_rate": review.get("bad_rate"),
            "review_count": review.get("review_count", 0),
            "bad_count": review.get("bad_count", 0),
            "themes": [
                {"theme": k, "count": v, "share": ratio(v, theme_total)}
                for k, v in sorted(themes.items(), key=lambda x: -x[1])
            ],
        },
        "activities": activities,
        "wechat": wechat,
        "wechat_net": sum(w["net"] for w in wechat),
        "stores": store_rows,
        "meta": build_meta(db, ctx, period, scope),
    }
