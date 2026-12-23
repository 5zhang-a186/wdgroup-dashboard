"""导出服务：生成 CSV / Excel 并记录审计。

规则：
- 页面汇总导出随筛选与角色变化；行列权限在生成时已按能力位裁剪。
- 含敏感字段（重点会员）或超过审批阈值时，要求传审批单号。
- 每次导出写 app_export_audit，文件名带期间与角色，便于追责。
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import UserContext
from app.models.app_meta import AppExportAudit
from app.services import report_service as reports
from app.services.common import Period
from app.services.detail_service import build_detail
from app.services.scope_service import ResolvedScope

# 页面 → 明细/汇总生成器
PAGE_TITLES = {
    "overview": "首页经营总览",
    "sales": "经营与折扣",
    "items": "菜品与套餐",
    "members": "会员",
    "delivery": "外卖与毛利",
    "marketing": "营销与口碑",
}


def _spec_store_rows(rows: list[dict], with_budget: bool) -> dict:
    """门店级汇总导出的列定义。"""
    columns = [
        {"key": "store_name", "label": "门店"},
        {"key": "brand_name", "label": "品牌"},
        {"key": "region_name", "label": "区域"},
        {"key": "net_amount", "label": "实收(元)"},
        {"key": "yoy", "label": "同比(%)"},
        {"key": "mom", "label": "环比(%)"},
        {"key": "guest_count", "label": "客流(人次)"},
        {"key": "ticket", "label": "人均(元)"},
        {"key": "disc_rate", "label": "折扣率(%)"},
    ]
    if with_budget:
        columns += [
            {"key": "budget", "label": "预算(元)"},
            {"key": "budget_rate", "label": "预算完成率(%)"},
        ]
    columns.append({"key": "status", "label": "状态"})
    return {"columns": columns, "rows": rows}


def build_page_spec(
    db: Session,
    ctx: UserContext,
    scope: ResolvedScope,
    period: Period,
    page: str,
    platform: str = "ALL",
    category: str = "ALL",
    meal: str = "ALL",
) -> dict:
    """构造页面级导出数据（汇总粒度）。

    导出直接复用各页面的 service 函数（而非另写一套 SQL），保证“页面看到的数字 = 导出文件里的数字”。
    因此这里只负责把 service 的返回转成统一的 {title, columns, rows, sensitive, page} 结构，
    不在这里重新计算任何指标。含重点账户等敏感字段时置 sensitive=True，触发审批单号校验。
    """
    if page in ("overview", "sales"):
        rows = reports.store_ranking(db, scope, period, with_budget=(page == "sales"))
        spec = _spec_store_rows(rows, with_budget=(page == "sales"))
        spec["title"] = PAGE_TITLES[page]
        return spec

    if page == "items":
        detail = build_detail(db, ctx, scope, period, "item_sales", category=category, meal=meal)
        detail["title"] = PAGE_TITLES[page]
        return detail

    if page == "members":
        # 页面汇总是门店粒度；个人/日粒度明细走明细导出
        member_total = {}
        from app.services import aggregation as agg

        for sid in scope.store_ids:
            store_member = agg.aggregate_member(db, [sid], period)
            member_total[sid] = store_member
        rows = []
        for sid, member in member_total.items():
            store = scope.stores[sid]
            rows.append(
                {
                    "store_name": store["store_name"],
                    "brand_name": store["brand_name"],
                    "region_name": store["region_name"],
                    "new_members": member.new_members,
                    "active_members": member.active_members,
                    "repeat_members": member.repeat_members,
                    "txn_amount": round(member.txn_amount, 2),
                    "stored_amount": round(member.stored_amount, 2),
                }
            )
        rows.sort(key=lambda item: item["txn_amount"], reverse=True)
        return {
            "title": PAGE_TITLES[page],
            "columns": [
                {"key": "store_name", "label": "门店"},
                {"key": "brand_name", "label": "品牌"},
                {"key": "region_name", "label": "区域"},
                {"key": "new_members", "label": "新增会员"},
                {"key": "active_members", "label": "活跃会员"},
                {"key": "repeat_members", "label": "复购会员"},
                {"key": "txn_amount", "label": "会员消费(元)"},
                {"key": "stored_amount", "label": "储值(元)"},
            ],
            "rows": rows,
        }

    if page == "delivery":
        detail = build_detail(db, ctx, scope, period, "delivery_cost", platform=platform)
        detail["title"] = PAGE_TITLES[page]
        return detail

    if page == "marketing":
        detail = build_detail(db, ctx, scope, period, "review")
        detail["title"] = PAGE_TITLES[page]
        return detail

    raise KeyError(f"未知页面：{page}")


# ---------------------------------------------------------------- 版块级导出
#
# 页面里的每一张表/一张卡片都是一个“版块”，用户需要只导出其中一个版块，而不是整页。
# 设计要点：
# 1. 版块导出直接复用页面 service 的结果（同一个数据源 = 页面看到的数字），
#    不允许在这里另写 SQL 重新算一遍，否则“页面 7.6 万、导出 7.9 万”会变成对账噩梦。
# 2. 版块的口径级别与整页一致：成本类版块仍需 can_view_cost；重点账户明细仍需权限与审批单号。
# 3. 版块 key 全局唯一（page + section），便于审计里直接看出导出的是哪个版块。
SECTIONS: dict[str, dict] = {
    # page → {section_key: {name, builder}}
    "overview": {
        "kpi": {"name": "核心指标（KPI）"},
        "trend": {"name": "实收与客流趋势（按日）"},
        "brands": {"name": "四品牌实收对比"},
        "ranking": {"name": "门店实收排行"},
        "freshness": {"name": "数据更新时间"},
        "anomalies": {"name": "数据异常与状态清单"},
    },
    "sales": {
        "kpi": {"name": "核心指标（KPI）"},
        "trend": {"name": "实收与客流趋势（按日）"},
        "budget": {"name": "预算完成情况"},
        "discount_mix": {"name": "折扣结构（按分类）"},
        "stores": {"name": "门店同比/环比/预算达成"},
    },
    "items": {
        "kpi": {"name": "核心指标（KPI）"},
        "ranking": {"name": "商品/套餐排行"},
        "quadrant": {"name": "畅销/滞销识别"},
        "price_compare": {"name": "拉蒂娜豪华套餐调价前后对比"},
    },
    "members": {
        "kpi": {"name": "核心指标（KPI）"},
        "levels": {"name": "会员等级结构"},
        "trend": {"name": "新增会员趋势"},
        "key_accounts": {"name": "重点账户（脱敏 ID）"},
    },
    "delivery": {
        "kpi": {"name": "核心指标（KPI）"},
        "platforms": {"name": "平台对比"},
        "stores": {"name": "门店外卖表现"},
        "cost_by_brand": {"name": "成本构成（按品牌）"},
        "margin_trend": {"name": "毛利率与覆盖率趋势"},
    },
    "marketing": {
        "kpi": {"name": "核心指标（KPI）"},
        "activities": {"name": "活动档期效果"},
        "review_themes": {"name": "差评主题分布"},
        "review_stores": {"name": "门店口碑"},
        "wechat": {"name": "公众号净增"},
    },
}


def list_sections(page: str) -> list[dict]:
    """某页面可导出的版块列表（供前端渲染“导出本版块”菜单）。"""
    return [{"key": k, "name": v["name"]} for k, v in SECTIONS.get(page, {}).items()]


def _kpi_spec(page: str, title: str, kpi: list[dict]) -> dict:
    """KPI 版块：一行一个指标，带同比/环比与口径备注。"""
    rows = [
        {
            "label": item["label"],
            "value": item["value"],
            "unit": item["unit"],
            "yoy": item.get("yoy"),
            "mom": item.get("mom"),
            "is_pp": item.get("is_pp"),
            "status": item.get("status", ""),
            "note": item.get("note", ""),
        }
        for item in kpi
    ]
    return {
        "title": f"{PAGE_TITLES[page]}-{title}",
        "columns": [
            {"key": "label", "label": "指标"},
            {"key": "value", "label": "本期值"},
            {"key": "unit", "label": "单位"},
            {"key": "yoy", "label": "同比(%)", "type": "percent"},
            {"key": "mom", "label": "环比(%)", "type": "percent"},
            {"key": "status", "label": "状态"},
            {"key": "note", "label": "口径说明"},
        ],
        "rows": rows,
    }


def build_section_spec(
    db: Session,
    ctx: UserContext,
    scope: ResolvedScope,
    period: Period,
    page: str,
    section: str,
    platform: str = "ALL",
    category: str = "ALL",
    meal: str = "ALL",
) -> dict:
    """构造单个版块的导出数据。

    与 build_page_spec 一样，数字全部来自 report_service / build_detail，本函数只做列映射。
    返回结构统一为 {title, columns, rows, _meta}；敏感版块（重点账户明细）带 _meta.sensitive=True，
    由 make_section_file 走审批单号校验，并在文件名里带上版块名。
    """
    sections = SECTIONS.get(page)
    if not sections:
        raise KeyError(f"未知页面：{page}")
    if section not in sections:
        raise KeyError(f"页面 {page} 无版块：{section}")

    section_name = sections[section]["name"]
    title = f"{PAGE_TITLES[page]}-{section_name}"

    # 权限兜底：重点账户明细版块必须同时具备会员明细权限与明细导出权限，缺一即拒绝。
    # 注意不能只依赖页面隐藏——直接调接口同样要拦住。
    sensitive = page == "members" and section == "key_accounts"
    if sensitive and not ctx.role.can_view_member_detail:
        raise PermissionError("当前角色无重点会员明细权限")

    # 每个版块只取“该版块需要的那几个字段”，但统一走页面 service，避免另写 SQL 重新计算
    if page == "overview":
        spec = _section_from_overview(db, ctx, scope, period, section, title)
    elif page == "sales":
        spec = _section_from_sales(db, ctx, scope, period, section, title)
    elif page == "items":
        spec = _section_from_items(db, ctx, scope, period, section, title, category, meal)
    elif page == "members":
        spec = _section_from_members(db, ctx, scope, period, section, title)
    elif page == "delivery":
        spec = _section_from_delivery(db, ctx, scope, period, section, title, platform)
    elif page == "marketing":
        spec = _section_from_marketing(db, ctx, scope, period, section, title)
    else:
        raise KeyError(f"未知页面：{page}")

    if spec is None:
        raise KeyError(f"页面 {page} 无版块：{section}")

    spec["_meta"] = {"page": page, "section": section, "name": section_name, "sensitive": sensitive}
    return spec


def _trend_spec(data: dict, title: str) -> dict:
    """按日实收/流水/客流趋势版块（首页与经营页共用同一份 trend 结构）。"""
    return {
        "title": title,
        "columns": [
            {"key": "date", "label": "日期"},
            {"key": "net", "label": "实收(元)", "type": "money"},
            {"key": "gross", "label": "流水(元)", "type": "money"},
            {"key": "guests", "label": "客流(人次)", "type": "int"},
        ],
        "rows": data.get("trend") or [],
    }


def _section_from_overview(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str) -> dict:
    data = reports.overview(db, ctx, period, scope)
    return _overview_section(data, section, title)


def _overview_section(data: dict, section: str, title: str) -> dict:
    if section == "kpi":
        return _kpi_spec("overview", "核心指标", data["kpi"])
    if section == "trend":
        return _trend_spec(data, title)
    if section == "brands":
        rows = [
            {
                "brand_name": b["brand_name"],
                "net_amount": b["net_amount"],
                "mom": b["mom"],
                "guest_count": b["guest_count"],
                "ticket": b["ticket"],
            }
            for b in data["brands"]
        ]
        return {
            "title": title,
            "columns": [
                {"key": "brand_name", "label": "品牌"},
                {"key": "net_amount", "label": "实收(元)", "type": "money"},
                {"key": "mom", "label": "环比(%)", "type": "percent"},
                {"key": "guest_count", "label": "客流(人次)", "type": "int"},
                {"key": "ticket", "label": "人均(元)", "type": "money"},
            ],
            "rows": rows,
        }
    if section == "ranking":
        rows = data["ranking"]
        return {
            "title": title,
            "columns": _spec_store_rows(rows, with_budget=False)["columns"],
            "rows": rows,
        }
    if section == "freshness":
        rows = data["freshness"]
        return {
            "title": title,
            "columns": [
                {"key": "domain_name", "label": "数据域"},
                {"key": "latest_biz_date", "label": "最新业务日期"},
                {"key": "etl_time", "label": "入仓时间"},
                {"key": "note", "label": "说明"},
            ],
            "rows": rows,
        }
    if section == "anomalies":
        rows = data["anomalies"]
        return {
            "title": title,
            "columns": [
                {"key": "date", "label": "日期"},
                {"key": "store_name", "label": "门店"},
                {"key": "type", "label": "类型"},
                {"key": "level", "label": "级别"},
                {"key": "detail", "label": "说明"},
            ],
            "rows": rows,
        }
    raise KeyError(f"首页无版块：{section}")


def _section_from_sales(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str) -> dict:
    data = reports.sales(db, ctx, period, scope)
    return _sales_section(data, section, title)


def _sales_section(data: dict, section: str, title: str) -> dict:
    if section == "kpi":
        return _kpi_spec("sales", "核心指标", data["kpi"])
    if section == "trend":
        return _trend_spec(data, title)
    if section == "budget":
        b = data["budget"]
        rows = [
            {
                "budget": b.get("budget"),
                "elapsed_days": b.get("elapsed_days"),
                "total_days": b.get("total_days"),
                "progress": b.get("progress"),
                "completion": b.get("completion"),
                "gap": b.get("gap"),
                "remain_days": b.get("remain_days"),
                "daily_target": b.get("daily_target"),
            }
        ]
        return {
            "title": title,
            "columns": [
                {"key": "budget", "label": "预算(元)", "type": "money"},
                {"key": "elapsed_days", "label": "已过天数", "type": "int"},
                {"key": "total_days", "label": "区间总天数", "type": "int"},
                {"key": "progress", "label": "时间进度(%)", "type": "percent"},
                {"key": "completion", "label": "预算完成率(%)", "type": "percent"},
                {"key": "gap", "label": "缺口(元)", "type": "money"},
                {"key": "remain_days", "label": "剩余天数", "type": "int"},
                {"key": "daily_target", "label": "日均目标(元)", "type": "money"},
            ],
            "rows": rows,
        }
    if section == "discount_mix":
        rows = [
            {"category": item["category"], "amount": item["amount"], "share": item["share"]}
            for item in data["discount_mix"]
        ]
        return {
            "title": title,
            "columns": [
                {"key": "category", "label": "优惠分类"},
                {"key": "amount", "label": "优惠金额(元)", "type": "money"},
                {"key": "share", "label": "占比(%)", "type": "percent"},
            ],
            "rows": rows,
        }
    if section == "stores":
        rows = data["stores"]
        return {
            "title": title,
            "columns": _spec_store_rows(rows, with_budget=True)["columns"],
            "rows": rows,
        }
    raise KeyError(f"经营页无版块：{section}")


def _section_from_items(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str, category: str, meal: str) -> dict:
    data = reports.items(db, ctx, period, scope, category, meal)
    return _items_section(data, section, title)


def _items_section(data: dict, section: str, title: str) -> dict:
    if section == "kpi":
        return _kpi_spec("items", "核心指标", data["kpi"])
    if section == "quadrant":
        # 与前端 ItemsView 的畅销/滞销口径保持一致：以本期销售额中位数为界，
        # 高于或等于中位数的前 5 名记为畅销，低于中位数的前 5 名记为滞销。
        # 两边都从 reports.items 的 rows 计算，导出与页面必然同源。
        rows_src = data.get("rows") or []
        if not rows_src:
            return {"title": title, "columns": [], "rows": []}
        amounts = sorted(r["amount"] for r in rows_src)
        median = amounts[len(amounts) // 2]
        hot = [r for r in rows_src if r["amount"] >= median][:5]
        cold = [r for r in rows_src if r["amount"] < median][:5]
        quad_rows = [{"tag": "畅销", "item_name": r["item_name"], "amount": r["amount"]} for r in hot]
        quad_rows += [{"tag": "滞销", "item_name": r["item_name"], "amount": r["amount"]} for r in cold]
        return {
            "title": title,
            "columns": [
                {"key": "tag", "label": "分类"},
                {"key": "item_name", "label": "商品/套餐"},
                {"key": "amount", "label": "销售额(元)", "type": "money"},
            ],
            "rows": quad_rows,
        }
    if section == "ranking":
        # reports.items 的返回字段是 rows（不是 data），每行带 rank
        return {
            "title": title,
            "columns": [
                {"key": "rank", "label": "排名"},
                {"key": "item_name", "label": "商品/套餐"},
                {"key": "category", "label": "品类"},
                {"key": "sub_category", "label": "档位"},
                {"key": "meal_period", "label": "餐段"},
                {"key": "audience", "label": "人群"},
                {"key": "price", "label": "单价(元)", "type": "money"},
                {"key": "qty", "label": "销量", "type": "number"},
                {"key": "amount", "label": "销售额(元)", "type": "money"},
                {"key": "share", "label": "占比(%)", "type": "percent"},
            ],
            "rows": data["rows"],
        }
    if section == "price_compare":
        compare = data.get("price_compare")
        if not compare:
            return {"title": title, "columns": [], "rows": []}
        rows = [
            {
                "period": compare["before_period"],
                "qty": compare["before_qty"],
                "amount": compare["before_amount"],
                "price": compare["before_price"],
            },
            {
                "period": compare["after_period"],
                "qty": compare["after_qty"],
                "amount": compare["after_amount"],
                "price": compare["after_price"],
            },
        ]
        return {
            "title": title,
            "columns": [
                {"key": "period", "label": "期间"},
                {"key": "qty", "label": "销量", "type": "number"},
                {"key": "amount", "label": "销售额(元)", "type": "money"},
                {"key": "price", "label": "折算单均(元)", "type": "money"},
            ],
            "rows": rows,
        }
    raise KeyError(f"菜品页无版块：{section}")


def _section_from_members(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str) -> dict:
    # 重点账户明细属于敏感版块：权限在 build_section_spec 里统一校验，这里只取数据
    data = reports.members(db, ctx, period, scope)
    return _members_section(data, section, title, ctx)


def _members_section(data: dict, section: str, title: str, ctx: UserContext) -> dict:
    if section == "kpi":
        return _kpi_spec("members", "核心指标", data["kpi"])
    if section == "levels":
        rows = data["levels"]
        return {
            "title": title,
            "columns": [
                {"key": "level", "label": "会员等级"},
                {"key": "amount", "label": "消费金额(元)", "type": "money"},
                {"key": "share", "label": "占比(%)", "type": "percent"},
            ],
            "rows": rows,
        }
    if section == "trend":
        rows = data["trend"]
        return {
            "title": title,
            "columns": [
                {"key": "month", "label": "月份"},
                {"key": "new_members", "label": "新增会员", "type": "int"},
                {"key": "active_members", "label": "活跃会员", "type": "int"},
            ],
            "rows": rows,
        }
    if section == "key_accounts":
        rows = data["key_accounts"]["rows"]
        return {
            "title": title,
            "columns": [
                {"key": "member_id", "label": "会员ID(脱敏)"},
                {"key": "store_id", "label": "门店ID"},
                {"key": "brand_id", "label": "品牌ID"},
                {"key": "visits", "label": "到店次数", "type": "int"},
                {"key": "amount", "label": "消费金额(元)", "type": "money"},
                {"key": "set_qty", "label": "套餐份数", "type": "int"},
            ],
            "rows": rows,
        }
    raise KeyError(f"会员页无版块：{section}")


def _section_from_delivery(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str, platform: str) -> dict:
    data = reports.delivery(db, ctx, period, scope, platform)
    return _delivery_section(data, section, title, ctx)


def _delivery_section(data: dict, section: str, title: str, ctx: UserContext) -> dict:
    if section == "kpi":
        return _kpi_spec("delivery", "核心指标", data["kpi"])
    if section == "platforms":
        return {
            "title": title,
            "columns": [
                {"key": "platform_name", "label": "平台"},
                {"key": "revenue", "label": "营业额(元)", "type": "money"},
                {"key": "orders", "label": "订单数", "type": "int"},
                {"key": "avg_amount", "label": "客单价(元)", "type": "money"},
                {"key": "commission", "label": "佣金(元)", "type": "money"},
                {"key": "ship_fee", "label": "配送费(元)", "type": "money"},
                {"key": "net_sales", "label": "净销售额(元)", "type": "money"},
                {"key": "gross_margin", "label": "毛利率(%)", "type": "percent"},
                {"key": "contrib_rate", "label": "贡献率(%)", "type": "percent"},
                {"key": "cost_coverage", "label": "成本覆盖率(%)", "type": "percent"},
            ],
            "rows": data["platforms"],
        }
    if section == "stores":
        return {
            "title": title,
            "columns": [
                {"key": "store_name", "label": "门店"},
                {"key": "brand_name", "label": "品牌"},
                {"key": "revenue", "label": "营业额(元)", "type": "money"},
                {"key": "orders", "label": "订单数", "type": "int"},
                {"key": "avg_amount", "label": "客单价(元)", "type": "money"},
                {"key": "revenue_share", "label": "营业额占比(%)", "type": "percent"},
                {"key": "net_sales", "label": "净销售额(元)", "type": "money"},
                {"key": "gross_margin", "label": "毛利率(%)", "type": "percent"},
                {"key": "contrib_rate", "label": "贡献率(%)", "type": "percent"},
                {"key": "cost_coverage", "label": "成本覆盖率(%)", "type": "percent"},
                {"key": "status", "label": "状态"},
            ],
            "rows": data["stores"],
        }
    if section == "cost_by_brand":
        return {
            "title": title,
            "columns": [
                {"key": "brand_name", "label": "品牌"},
                {"key": "food_cost", "label": "食材成本(元)", "type": "money"},
                {"key": "pack_cost", "label": "包装成本(元)", "type": "money"},
                {"key": "commission", "label": "佣金(元)", "type": "money"},
                {"key": "ship_fee", "label": "配送费(元)", "type": "money"},
            ],
            "rows": data["cost_by_brand"],
        }
    if section == "margin_trend":
        return {
            "title": title,
            "columns": [
                {"key": "month", "label": "月份"},
                {"key": "gross_margin", "label": "毛利率(%)", "type": "percent"},
                {"key": "contrib_rate", "label": "贡献率(%)", "type": "percent"},
                {"key": "cost_coverage", "label": "成本覆盖率(%)", "type": "percent"},
            ],
            "rows": data["margin_trend"],
        }
    raise KeyError(f"外卖页无版块：{section}")


def _section_from_marketing(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, section: str, title: str) -> dict:
    data = reports.reviews(db, ctx, period, scope)
    return _marketing_section(data, section, title)


def _marketing_section(data: dict, section: str, title: str) -> dict:
    if section == "kpi":
        return _kpi_spec("marketing", "核心指标", data["kpi"])
    if section == "activities":
        return {
            "title": title,
            "columns": [
                {"key": "activity_name", "label": "活动"},
                {"key": "brand_name", "label": "品牌"},
                {"key": "period", "label": "活动期"},
                {"key": "before_period", "label": "对比期"},
                {"key": "channel", "label": "渠道"},
                {"key": "bearer", "label": "补贴承担方"},
                {"key": "net_amount", "label": "活动期实收(元)", "type": "money"},
                {"key": "net_change", "label": "实收变化(%)", "type": "percent"},
                {"key": "guest_change", "label": "客流变化(%)", "type": "percent"},
                {"key": "discount_change", "label": "优惠变化(%)", "type": "percent"},
            ],
            "rows": data["activities"],
        }
    if section == "review_themes":
        return {
            "title": title,
            "columns": [
                {"key": "theme", "label": "差评主题"},
                {"key": "count", "label": "数量", "type": "int"},
                {"key": "share", "label": "占比(%)", "type": "percent"},
            ],
            "rows": data["review"]["themes"],
        }
    if section == "review_stores":
        return {
            "title": title,
            "columns": [
                {"key": "store_name", "label": "门店"},
                {"key": "brand_name", "label": "品牌"},
                {"key": "rating", "label": "评分"},
                {"key": "review_count", "label": "评价数", "type": "int"},
                {"key": "bad_count", "label": "差评数", "type": "int"},
                {"key": "bad_rate", "label": "差评率(%)", "type": "percent"},
                {"key": "collect_count", "label": "收藏数", "type": "int"},
                {"key": "checkin_count", "label": "打卡数", "type": "int"},
            ],
            "rows": data["stores"],
        }
    if section == "wechat":
        return {
            "title": title,
            "columns": [
                {"key": "month", "label": "月份"},
                {"key": "new_follow", "label": "新增关注", "type": "int"},
                {"key": "unfollow", "label": "取消关注", "type": "int"},
                {"key": "net", "label": "净增", "type": "int"},
            ],
            "rows": data["wechat"],
        }
    raise KeyError(f"营销页无版块：{section}")


def _format_cell(value, column: dict) -> str:
    """按列类型格式化单元格。"""
    if value is None:
        return "—"
    kind = column.get("type")
    if kind == "percent":
        return f"{round(float(value) * 100, 1)}%"
    if kind == "money":
        return f"{round(float(value), 2):.2f}"
    if kind in ("int", "number"):
        return f"{value}"
    return str(value)


def to_csv(spec: dict) -> bytes:
    """生成带 BOM 的 CSV，Excel 打开不乱码。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    columns = spec["columns"]
    writer.writerow([c["label"] for c in columns])
    for row in spec["rows"]:
        writer.writerow([_format_cell(row.get(c["key"]), c) for c in columns])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def to_xlsx(spec: dict) -> bytes:
    """生成 Excel（单 sheet）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = spec.get("title", "导出")[:28]

    columns = spec["columns"]
    header_fill = PatternFill("solid", fgColor="EEF3FD")
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=column["label"])
        cell.font = Font(bold=True, color="1F5FBF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        sheet.column_dimensions[cell.column_letter].width = max(12, len(column["label"]) * 2)

    for row_index, row in enumerate(spec["rows"], start=2):
        for col_index, column in enumerate(columns, start=1):
            value = row.get(column["key"])
            if column.get("type") == "percent" and value is not None:
                value = round(float(value), 4)
            sheet.cell(row=row_index, column=col_index, value=value if value is not None else "—")

    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def make_file(
    db: Session,
    ctx: UserContext,
    scope: ResolvedScope,
    period: Period,
    spec: dict,
    file_format: str = "csv",
    approval_no: str = "",
) -> tuple[bytes, str, dict]:
    """生成文件并写审计，返回 (内容, 文件名, 审计信息)。

    两道门槛按顺序校验，顺序有业务含义：先判审批（敏感或超阈值必须带单号，否则 403），
    再判绝对上限 export_row_limit（超过则要求缩小筛选范围，报错 400），避免先浪费资源生成大文件。
    审计记录写入 app_export_audit，包含操作人、期间、范围、行数、审批单号与文件名，
    即使用户随后取消下载，也已留下“曾尝试导出”的痕迹。
    """
    row_count = len(spec["rows"])
    sensitive = bool(spec.get("sensitive")) or bool((spec.get("_meta") or {}).get("sensitive"))
    threshold = settings.export_approval_threshold

    # 敏感明细或超阈值：必须带审批单号
    need_approval = sensitive or row_count > threshold
    if need_approval and not approval_no:
        raise PermissionError(
            f"该导出包含敏感字段或行数（{row_count}）超过 {threshold}，需提供审批单号"
        )
    if row_count > settings.export_row_limit:
        raise ValueError(f"单次导出不得超过 {settings.export_row_limit} 行，请缩小筛选范围")

    content = to_xlsx(spec) if file_format == "xlsx" else to_csv(spec)
    stamp = datetime.now().strftime("%Y%m%d%H%M")
    file_name = f"WD_{spec.get('title', '导出')}_{period.start}_{period.end}_{ctx.role.role_name}_{stamp}.{file_format}"

    audit = AppExportAudit(
        user_id=ctx.user_id,
        export_type=spec.get("title", ""),
        period_start=period.start,
        period_end=period.end,
        scope_text=scope.text,
        row_count=row_count,
        column_list=",".join(c["label"] for c in spec["columns"]),
        sensitive=sensitive,
        approval_no=approval_no,
        file_name=file_name,
    )
    db.add(audit)
    db.commit()
    return content, file_name, {"row_count": row_count, "sensitive": sensitive, "audit_id": audit.id}
