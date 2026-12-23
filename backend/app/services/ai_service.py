"""AI 问数与月报。

设计原则（与需求文档第十一章一致）：
- 只回答白名单指标，越权或未定义指标明确拒答，不猜。
- 数字全部来自后端聚合结果，文字只做解释，不自造数值。
- 每个回答都带口径版本、期间、范围与明细追溯标识。
- 提问与返回范围写入审计。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.deps import UserContext
from app.models.app_meta import AppQueryAudit
from app.services import aggregation as agg
from app.services import report_service as reports
from app.services.common import Period, growth, ratio
from app.services.scope_service import ResolvedScope

# 白名单：问题必须命中其中之一，否则拒答
WHITELIST = ["实收", "客流", "人均", "折扣率", "新增会员", "外卖", "毛利率", "贡献率", "差评", "预算", "菜品", "套餐"]


def _table(columns: list[dict], rows: list[dict]) -> dict:
    return {"columns": columns, "rows": rows}


def _reference(period: Period, scope: ResolvedScope, extra: str = "") -> str:
    base = f"期间 {period.text} · {scope.text} · 口径版本 {reports.METRIC_VERSION}"
    return f"{base} · {extra}" if extra else base


def _shift_to_last_month(period: Period) -> Period:
    """把“上月”这类相对时间解析为具体期间。"""
    from app.services.common import month_end, month_start, shift_month

    last = shift_month(period.end.strftime("%Y-%m"), -1)
    return Period(month_start(last), month_end(last), "上月")


def ask(
    db: Session,
    ctx: UserContext,
    scope: ResolvedScope,
    period: Period,
    question: str,
) -> dict:
    """回答自然语言问题。

    这里不是“让大模型直接编数字”，而是规则驱动的受控问答（白名单意图匹配）：
    1. 问题必须先命中 WHITELIST 里的指标词，否则直接返回 answerable=False，并说明支持范围，
       避免对“没听懂”的问题硬编一个看似合理的结论；
    2. 每个意图分支都只调用与页面相同的聚合函数（scope/period 完全一致），数字天然可回溯；
    3. 语句里出现“上月/上个月”时把期间整体前移一个月，其余一律按当前筛选期间；
    4. 所有回答都会带上 reference（口径说明）由 ask_and_audit 追加审计。
    该实现不依赖任何外部模型服务，可离线运行，也便于后续替换为真实 LLM 时保持口径不变。
    """
    text = question.strip()
    # 时间粒度对比必须优先于“上月/上个月 整体前移”的兜底：
    # “本月实收和上月对比”里既有“本月”又有“上月”，若先走兜底会把整个期间前移成上月再比较，
    # 导致“本月 vs 上月”被算成“上月 vs 上上月”。对比分支自己解析两个时间区间。
    compare_periods = _parse_compare_periods(text, period)
    if compare_periods:
        return _answer_period_compare(db, ctx, scope, period, compare_periods)
    target = _shift_to_last_month(period) if ("上月" in text or "上个月" in text) else period
    hit = [w for w in WHITELIST if w in text]
    if not hit:
        return {
            "answerable": False,
            "summary": "这个问题暂时无法映射到已定义的指标。当前支持：实收/客流/人均、折扣率、新增会员、外卖表现、毛利率与贡献率、差评主题、预算完成、菜品套餐。",
            "table": None,
            "bullets": [],
            "reference": "未命中指标白名单",
        }

    # 实收下滑（含量价归因）
    if ("下滑" in text or "下降" in text) and ("实收" in text or "营收" in text):
        return _answer_decline(db, ctx, scope, target)

    if "外卖" in text or "平台" in text:
        return _answer_delivery(db, ctx, scope, target)

    if "毛利" in text or "贡献" in text:
        return _answer_margin(db, ctx, scope, target)

    if "差评" in text or "口碑" in text or "星级" in text:
        return _answer_review(db, scope, target)

    if "预算" in text or "完成率" in text:
        return _answer_budget(db, scope, target)

    if "会员" in text:
        return _answer_member(db, scope, target)

    if "菜品" in text or "套餐" in text or "畅销" in text:
        return _answer_items(db, scope, target)

    # 时间粒度对比：命中“比/对比/环比/同比”且能解析出两个时间区间时走对比分支
    periods = _parse_compare_periods(text, period)
    if periods:
        return _answer_period_compare(db, ctx, scope, period, periods)

    return _answer_overview(db, scope, target)


def _answer_overview(db: Session, scope: ResolvedScope, period: Period) -> dict:
    cur = agg.aggregate_sales(db, scope.store_ids, period)
    compare = agg.comparable_stores(db, scope.store_ids, scope.stores, period)
    comp_cur = agg.aggregate_sales(db, compare["comparable"], period)
    comp_prev = agg.aggregate_sales(db, compare["comparable"], compare["prior"])
    return {
        "answerable": True,
        "summary": (
            f"本期实收 {cur.net:,.0f} 元，客流 {cur.guests:,} 人次，人均 "
            f"{(ratio(cur.net, cur.guests) or 0):.1f} 元，折扣率 {(ratio(cur.discount, cur.gross) or 0) * 100:.1f}%。"
            f"同比按 {len(compare['comparable'])} 家可比门店计算为 {(growth(comp_cur.net, comp_prev.net) or 0) * 100:.1f}%。"
        ),
        "table": _table(
            [
                {"key": "label", "label": "指标"},
                {"key": "value", "label": "本期", "align": "right"},
                {"key": "prior", "label": "去年同期(可比)", "align": "right"},
                {"key": "yoy", "label": "同比", "align": "right"},
            ],
            [
                {"label": "实收(元)", "value": f"{cur.net:,.0f}", "prior": f"{comp_prev.net:,.0f}",
                 "yoy": f"{(growth(comp_cur.net, comp_prev.net) or 0) * 100:.1f}%"},
                {"label": "客流(人次)", "value": f"{cur.guests:,}", "prior": f"{comp_prev.guests:,}",
                 "yoy": f"{(growth(comp_cur.guests, comp_prev.guests) or 0) * 100:.1f}%"},
            ],
        ),
        "bullets": [],
        "reference": _reference(period, scope, "同比仅含可比门店"),
    }


# ---------------------------------------------------------------- 时间粒度对比
# 设计要点：不做“任意自然语言理解”，只识别一组明确的相对时间词，把问题拆成
# 两个具体区间再取数比较。所有数字仍走聚合函数，保证与页面同源；
# 无法解析成两个区间时返回 None，交回原流程，避免误判把普通问题吞掉。

# 相对时间词 → (相对“当前数据截止日”的月份偏移, 展示名)。
# 必须按词长从长到短匹配，且先匹配到的词要占位屏蔽，避免“上上月”被“上月”子串误匹配。
_MONTH_WORDS: list[tuple[tuple[str, ...], int, str]] = [
    (("上上个月", "上上月"), -2, "上上月"),
    (("去年同月", "去年这个月", "去年同期"), -12, "去年同期"),
    (("这个月", "本月", "当月"), 0, "本月"),
    (("上个月", "上月"), -1, "上月"),
]


def _month_period(anchor: Period, offset: int, label: str) -> Period:
    """以 anchor.end 所在月份为基准，偏移 offset 个月，返回该月区间并带展示标签。

    为什么以 anchor.end 而非系统当天为基准：页面期间锚定在数据截止日（data_cutoff），
    对比必须与页面同一时间锚点，否则会出现“本月只有几天数据”的失真。
    当月（offset=0）必须截至数据截止日而非月末：未来日期没有数据，用整月会把
    “本月”语义夸大成含 0 值的完整月，导致同比/环比口径不一致。
    """
    from app.services.common import month_end, month_start, shift_month

    month = shift_month(anchor.end.strftime("%Y-%m"), offset)
    start, end = month_start(month), month_end(month)
    if offset == 0:
        end = anchor.end
    return Period(start, end, label)


def _parse_compare_periods(text: str, anchor: Period) -> tuple[Period, Period] | None:
    """从问题里解析出“对比的两个时间区间”，返回 (基准期 base, 对比期 target)。

    识别策略：
    1. 只对出现“同比/环比/对比/相比/比上/比”等显式比较词的问题启用，避免“比如/比较好”误判；
    2. 按词长优先扫描时间词，命中后把该词抹成占位符，防止子串重复计数；
    3. 语义方向：中文“A 比 B”中 A 是被比较的对象（target），B 是基准（base）；
       “A 和 B 对比”无方向，默认先出现的为 base、后出现的为 target。
    解析不出两个区间就返回 None，由原问数流程兜底。
    """
    # 入口需出现显式比较词；单独“比”要排除“比如/比较/比例/对比”等误判用法
    if not any(k in text for k in ("同比", "环比", "对比", "相比", "比上")):
        if "比" not in text:
            return None
        # 去掉“比如/比较/比例/占比/比重”这类非比较用法后，若仍有“比”才视为比较意图
        stripped = text
        for noise in ("比如", "比较", "比例", "占比", "比重", "性价比"):
            stripped = stripped.replace(noise, "")
        if "比" not in stripped:
            return None
    # 比较词位置必须晚于第一个时间词：避免“和上月相比，本月…”、“本月实收和上月对比”这类
    # 先说时间词、后说比较词的句式被拆成两个时间区间；只保留时间词之后出现的比较词
    first_time_pos = min(
        (pos for words, _offset, _label in _MONTH_WORDS for w in words if (pos := text.find(w)) >= 0),
        default=-1,
    )
    if first_time_pos >= 0:
        tail = text[first_time_pos:]
        if not any(k in tail for k in ("同比", "环比", "对比", "相比", "比上")):
            if "比" not in tail:
                return None
            stripped_tail = tail
            for noise in ("比如", "比较", "比例", "占比", "比重", "性价比"):
                stripped_tail = stripped_tail.replace(noise, "")
            if "比" not in stripped_tail:
                return None

    found: list[tuple[int, Period]] = []
    remaining = text
    # 多轮扫描：每轮按词长优先匹配一个词并抹掉，直到没有新命中。
    # 只扫一轮会因“上个月”先于“这个月”被词表顺序处理而漏掉后面的词。
    while True:
        hit: tuple[int, int, Period] | None = None
        for words, offset, label in _MONTH_WORDS:
            for w in words:
                pos = remaining.find(w)
                if pos >= 0:
                    hit = (pos, len(w), _month_period(anchor, offset, label))
                    break
            if hit:
                break
        if not hit:
            break
        pos, length, p = hit
        found.append((pos, p))
        remaining = remaining[:pos] + ("\0" * length) + remaining[pos + length:]

    found.sort(key=lambda x: x[0])
    uniq: list[tuple[int, Period]] = []
    for pos, p in found:
        if not any(p.start == u.start and p.end == u.end for _, u in uniq):
            uniq.append((pos, p))

    if len(uniq) >= 2:
        # 只取最先出现的两个时间词作为对比双方：第三个时间段（如“比上月和去年同月”）
        # 超出当前对比白名单的表达能力，忽略它而不是错误配对
        (a_pos, a), (b_pos, b) = uniq[0], uniq[1]
        between = text[a_pos:b_pos]
        # “A 比 B”：A 是 target（被比较）、B 是 base（基准）；
        # 若区间里是“对比/相比/环比”等无方向词，则按出现顺序 A=base、B=target。
        # 判断前先把无方向词从 between 里剔除：否则“本月…和上月对比”中的“对比”里含“比”，
        # 会被误判成方向词把 A/B 对调，输出“上月 vs 本月 +27.7%”（方向相反）。
        directional = between
        for neutral in ("对比", "相比", "环比", "同比", "比较", "比例", "比如"):
            directional = directional.replace(neutral, "")
        if "比" in directional:
            # “A 比 B”：A 是被比较对象(target)，B 是基准(base)
            return b, a
        # 无方向句式（“A 和 B 对比”）：语义上以先出现的 A 为被比较对象(target)、后出现的 B 为基准(base)，
        # 即“本月实收和上月对比”读作“本月较上月”，与口语理解一致。
        return b, a
    if len(uniq) == 1 and ("同比" in text or "环比" in text):
        cur = uniq[0][1]
        # 单时间词 + 同比/环比：按“整月/整段”取邻期，而不是按天数等长滑动。
        # 用 cur.previous() 会把“上月(11月整月)”的环比算成 10-02~10-31（少一天）导致口径错位；
        # 这里按自然月对齐：整月（起止都在月初/月末）取上一个/去年同月；非整月（如本月截至 cutoff）取相同日数区间。
        if _is_full_month(cur):
            from app.services.common import month_end, month_start, shift_month

            offset = -12 if "同比" in text else -1
            month = shift_month(cur.end.strftime("%Y-%m"), offset)
            other = Period(month_start(month), month_end(month), "同比区间" if "同比" in text else "环比区间")
        else:
            other = cur.previous_year() if "同比" in text else cur.previous()
        return other, cur
    return None


def _is_full_month(period: Period) -> bool:
    """判断期间是否正好是一个完整自然月（起于 1 号、止于该月最后一天）。"""
    from app.services.common import month_end

    return period.start.day == 1 and period.end == month_end(period.end.strftime("%Y-%m"))


def _label(period: Period) -> str:
    """期间展示名：优先用相对时间词标签，否则用区间文本。"""
    return period.label or period.text


def _answer_period_compare(
    db: Session, ctx: UserContext, scope: ResolvedScope, anchor: Period, periods: tuple[Period, Period]
) -> dict:
    """按两个时间区间对比白名单指标：实收/客流/人均/折扣率。"""
    # 约定：periods = (base 基准期, target 对比期)，变化 = (target - base) / base。
    # summary 固定“base → target”语序并写明两个期别标签，避免“本月 13,801,318 元，上月 17,626,004 元”
    # 这种先后混淆读反方向；表格列顺序也按 base 在左、target 在右。
    base, target = periods
    cur = agg.aggregate_sales(db, scope.store_ids, target)
    prev = agg.aggregate_sales(db, scope.store_ids, base)

    def _pct(v: float | None) -> str:
        return "—" if v is None else f"{v * 100:+.1f}%"

    def _pp(a: float | None, b: float | None) -> str:
        return "—" if a is None or b is None else f"{(a - b) * 100:+.1f}pp"

    cur_avg, prev_avg = ratio(cur.net, cur.guests), ratio(prev.net, prev.guests)
    cur_disc, prev_disc = ratio(cur.discount, cur.gross), ratio(prev.discount, prev.gross)

    return {
        "answerable": True,
        "summary": (
            f"{_label(target)} 实收 {cur.net:,.0f} 元，{_label(base)} 实收 {prev.net:,.0f} 元，"
            f"{_label(target)}较{_label(base)} {_pct(growth(cur.net, prev.net))}。"
        ),
        "table": _table(
            [
                {"key": "label", "label": "指标"},
                {"key": "base", "label": _label(base), "align": "right"},
                {"key": "target", "label": _label(target), "align": "right"},
                {"key": "delta", "label": "变化", "align": "right"},
            ],
            [
                {"label": "实收(元)", "base": f"{prev.net:,.0f}", "target": f"{cur.net:,.0f}",
                 "delta": _pct(growth(cur.net, prev.net))},
                {"label": "客流(人次)", "base": f"{prev.guests:,}", "target": f"{cur.guests:,}",
                 "delta": _pct(growth(cur.guests, prev.guests))},
                {"label": "人均消费(元)", "base": "—" if prev_avg is None else f"{prev_avg:.1f}",
                 "target": "—" if cur_avg is None else f"{cur_avg:.1f}",
                 "delta": _pct(growth(cur_avg, prev_avg))},
                {"label": "折扣率", "base": "—" if prev_disc is None else f"{prev_disc * 100:.1f}%",
                 "target": "—" if cur_disc is None else f"{cur_disc * 100:.1f}%",
                 "delta": _pp(cur_disc, prev_disc)},
            ],
        ),
        "bullets": [f"对比口径：{target.text} 相对 {base.text}；比率型指标以百分点差(pp)表示。"],
        "reference": _reference(anchor, scope, f"时间粒度对比：{base.text} vs {target.text}"),
    }


def _answer_decline(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period) -> dict:
    """实收下滑门店 + 量价归因。"""
    rows = []
    for sid in scope.store_ids:
        store = scope.stores[sid]
        compare = agg.comparable_stores(db, [sid], scope.stores, period)
        if not compare["comparable"]:
            continue
        cur = agg.aggregate_sales(db, [sid], period)
        prior = agg.aggregate_sales(db, [sid], compare["prior"])
        yoy = growth(cur.net, prior.net)
        if yoy is None:
            continue
        rows.append(
            {
                "store_name": store["store_name"],
                "brand_name": store["brand_name"],
                "net_amount": round(cur.net, 2),
                "yoy": yoy,
                "guest_yoy": growth(cur.guests, prior.guests),
                "ticket_yoy": growth(ratio(cur.net, cur.guests), ratio(prior.net, prior.guests)),
                "guests": cur.guests,
                "ticket": ratio(cur.net, cur.guests),
                "prior_guests": prior.guests,
                "prior_ticket": ratio(prior.net, prior.guests),
            }
        )

    rows.sort(key=lambda x: x["yoy"])
    declining = [r for r in rows if r["yoy"] < 0]
    for r in rows:
        r["yoy_text"] = f"{r['yoy'] * 100:+.1f}%"
        r["guest_yoy_text"] = "—" if r["guest_yoy"] is None else f"{r['guest_yoy'] * 100:+.1f}%"
        r["ticket_yoy_text"] = "—" if r["ticket_yoy"] is None else f"{r['ticket_yoy'] * 100:+.1f}%"

    shown = declining[:8] if declining else rows[:8]
    total_drop = sum(abs(r["net_amount"] - r["net_amount"] / (1 + r["yoy"])) for r in declining)

    bullets = []
    if shown:
        top = shown[0]
        # 量价归因：客流贡献 + 人均贡献 + 交叉项
        guest_base = top["prior_guests"] or 0
        ticket_base = top["prior_ticket"] or 0
        guest_effect = (top["guests"] - guest_base) * ticket_base
        ticket_effect = ((top["ticket"] or 0) - ticket_base) * guest_base
        cross = (top["guests"] - guest_base) * ((top["ticket"] or 0) - ticket_base)
        bullets = [
            f"{top['store_name']}量价归因：客流贡献 {guest_effect:,.0f} 元，人均贡献 {ticket_effect:,.0f} 元，交叉项 {cross:,.0f} 元。",
            "同比按可比门店计算，新店与闭店门店已排除。",
        ]

    summary = (
        f"本期实收同比下滑门店 {len(declining)} 家，下滑合计约 {total_drop:,.0f} 元。"
        if declining
        else "本期可比门店中没有实收同比下滑的门店，以下列出同比表现最弱的门店供核对。"
    )

    return {
        "answerable": True,
        "summary": summary,
        "table": _table(
            [
                {"key": "store_name", "label": "门店"},
                {"key": "net_amount", "label": "实收", "align": "right", "type": "money"},
                {"key": "yoy_text", "label": "实收同比", "align": "right"},
                {"key": "guest_yoy_text", "label": "客流同比", "align": "right"},
                {"key": "ticket_yoy_text", "label": "人均同比", "align": "right"},
            ],
            shown,
        ),
        "bullets": bullets,
        "reference": _reference(period, scope, "同比仅含可比门店"),
    }


def _answer_delivery(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period) -> dict:
    cur = agg.aggregate_delivery(db, scope.store_ids, period)
    by_platform = agg.aggregate_delivery_by_platform(db, scope.store_ids, period)
    platforms = agg.load_platforms(db)
    can_cost = ctx.role.can_view_cost
    rows = []
    for pid, d in by_platform.items():
        rows.append(
            {
                "platform_name": platforms.get(pid, {}).get("platform_name", pid),
                "revenue": round(d.revenue, 2),
                "orders": d.orders,
                "avg_amount": ratio(d.revenue, d.orders),
                "share": ratio(d.revenue, cur.revenue),
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered) if can_cost else None,
            }
        )
    rows.sort(key=lambda x: x["revenue"], reverse=True)
    return {
        "answerable": True,
        "summary": (
            f"本期外卖营业额 {cur.revenue:,.0f} 元，有效单量 {cur.orders:,} 单，"
            f"单均 {(ratio(cur.revenue, cur.orders) or 0):.1f} 元，"
            f"毛利率 {(ratio(cur.gross_profit, cur.net_sales_covered) or 0) * 100:.1f}%（成本覆盖 "
            f"{(ratio(cur.orders_covered, cur.orders) or 0) * 100:.0f}%）。"
        ),
        "table": _table(
            [
                {"key": "platform_name", "label": "平台"},
                {"key": "revenue", "label": "营业额", "align": "right", "type": "money"},
                {"key": "orders", "label": "单量", "align": "right", "type": "int"},
                {"key": "avg_amount", "label": "单均", "align": "right", "type": "number"},
                {"key": "gross_margin", "label": "毛利率", "align": "right", "type": "percent"},
            ],
            rows,
        ),
        "bullets": ["成本与佣金口径待财务确认；缺成本门店在页面标记“待补”。"],
        "reference": _reference(period, scope, "成本口径待财务确认"),
    }


def _answer_margin(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period) -> dict:
    can_cost = ctx.role.can_view_cost
    if not can_cost:
        return {
            "answerable": False,
            "summary": "当前角色无成本与毛利查看权限，无法回答该问题。",
            "table": None,
            "bullets": [],
            "reference": _reference(period, scope, "权限受限"),
        }
    rows = []
    for bid in sorted({s["brand_id"] for s in scope.stores.values() if s["store_id"] in scope.store_ids}):
        ids = [sid for sid in scope.store_ids if scope.stores[sid]["brand_id"] == bid]
        d = agg.aggregate_delivery(db, ids, period)
        if d.revenue == 0:
            continue
        rows.append(
            {
                "brand_name": scope.stores[ids[0]]["brand_name"],
                "revenue": round(d.revenue, 2),
                "net_sales": round(d.net_sales_covered, 2),
                "gross_margin": ratio(d.gross_profit, d.net_sales_covered),
                "contrib_rate": ratio(d.contribution, d.net_sales_settled),
                "cost_coverage": ratio(d.orders_covered, d.orders),
            }
        )
    total = agg.aggregate_delivery(db, scope.store_ids, period)
    return {
        "answerable": True,
        "summary": (
            f"集团毛利率 {(ratio(total.gross_profit, total.net_sales_covered) or 0) * 100:.1f}%，"
            f"扣费后贡献率 {(ratio(total.contribution, total.net_sales_settled) or 0) * 100:.1f}%，"
            f"成本覆盖率 {(ratio(total.orders_covered, total.orders) or 0) * 100:.1f}%。"
        ),
        "table": _table(
            [
                {"key": "brand_name", "label": "品牌"},
                {"key": "revenue", "label": "外卖营业额", "align": "right", "type": "money"},
                {"key": "net_sales", "label": "净销售额(覆盖)", "align": "right", "type": "money"},
                {"key": "gross_margin", "label": "毛利率", "align": "right", "type": "percent"},
                {"key": "contrib_rate", "label": "贡献率", "align": "right", "type": "percent"},
                {"key": "cost_coverage", "label": "成本覆盖", "align": "right", "type": "percent"},
            ],
            rows,
        ),
        "bullets": ["毛利率按已取得成本的订单计算；覆盖不足时比率仅代表已覆盖部分。"],
        "reference": _reference(period, scope, "成本与佣金口径待财务确认"),
    }


def _answer_review(db: Session, scope: ResolvedScope, period: Period) -> dict:
    review = agg.aggregate_reviews(db, scope.store_ids, period)
    themes = sorted(review.get("themes", {}).items(), key=lambda x: -x[1])
    total_bad = sum(v for _, v in themes) or 1
    return {
        "answerable": True,
        "summary": (
            f"快照 {review.get('snapshot_date') or '—'}：评价 {review.get('review_count', 0):,} 条，"
            f"平均星级 {(review.get('rating') or 0):.2f}，差评率 {(review.get('bad_rate') or 0) * 100:.1f}%，"
            f"差评 {review.get('bad_count', 0)} 条。"
        ),
        "table": _table(
            [
                {"key": "theme", "label": "差评主题"},
                {"key": "count", "label": "条数", "align": "right", "type": "int"},
                {"key": "share", "label": "占比", "align": "right", "type": "percent"},
            ],
            [{"theme": k, "count": v, "share": ratio(v, total_bad)} for k, v in themes],
        ),
        "bullets": ["差评阈值为 1–3.5 星；主题为 AI 归纳结果，需人工复核。"],
        "reference": _reference(period, scope, "数据来自月度快照，非实时"),
    }


def _answer_budget(db: Session, scope: ResolvedScope, period: Period) -> dict:
    cur = agg.aggregate_sales(db, scope.store_ids, period)
    budget = agg.aggregate_budget(db, scope.store_ids, period)
    gap = budget["budget"] - cur.net
    remain = max(0, budget["total_days"] - budget["elapsed_days"])
    return {
        "answerable": True,
        "summary": (
            f"本期预算 {budget['budget']:,.0f} 元，实收 {cur.net:,.0f} 元，"
            f"完成率 {(ratio(cur.net, budget['budget']) or 0) * 100:.1f}%，缺口 {gap:,.0f} 元；"
            f"时间进度 {(budget['progress'] or 0) * 100:.1f}%，剩余 {remain} 天，"
            f"剩余日均目标 {(gap / remain if remain else 0):,.0f} 元。"
        ),
        "table": None,
        "bullets": ["预算由财务下发；未下发时完成率显示“未下发”，不按 0 计算。"],
        "reference": _reference(period, scope, "预算按月折算至当前区间"),
    }


def _answer_member(db: Session, scope: ResolvedScope, period: Period) -> dict:
    member = agg.aggregate_member(db, scope.store_ids, period)
    key = agg.aggregate_key_accounts(db, scope.store_ids, period)
    return {
        "answerable": True,
        "summary": (
            f"本期新增会员 {member.new_members:,} 人，活跃 {member.active_members:,} 人，"
            f"复购 {member.repeat_members:,} 人，会员消费 {member.txn_amount:,.0f} 元，"
            f"重点账户消费占比 {(ratio(key['total'], member.txn_amount) or 0) * 100:.1f}%。"
        ),
        "table": None,
        "bullets": ["重点账户默认脱敏 ID；明细需单独授权。"],
        "reference": _reference(period, scope, "按会员 ID 去重"),
    }


def _answer_items(db: Session, scope: ResolvedScope, period: Period) -> dict:
    rows = agg.aggregate_items(db, scope.store_ids, period)
    top = rows[:6]
    return {
        "answerable": True,
        "summary": f"本期菜品销售额合计 {sum(r['amount'] for r in rows):,.0f} 元，销售额第一为 {top[0]['item_name'] if top else '—'}。",
        "table": _table(
            [
                {"key": "item_name", "label": "商品/套餐"},
                {"key": "qty", "label": "销量", "align": "right", "type": "number"},
                {"key": "amount", "label": "销售额", "align": "right", "type": "money"},
                {"key": "share", "label": "占比", "align": "right", "type": "percent"},
            ],
            top,
        ),
        "bullets": [],
        "reference": _reference(period, scope),
    }


def monthly_report(db: Session, ctx: UserContext, scope: ResolvedScope, period: Period) -> dict:
    """生成月度报告（Markdown + 结构化摘要）。

    月报内容全部来自各专题页的 service 返回，不新增任何取数逻辑，确保“月报里的数字能在专题页复现”。
    文案里固定带三类免责/溯源信息，导出后仍能自证口径：
    - 口径版本与可比门店数（同比只认可比门店）；
    - “成本口径待财务确认”适用于毛利率/贡献率等成本相关指标；
    - “AI 归纳，待人工复核”用于差评主题等归纳性结论，不能直接当作结论对外引用。
    返回结构里既给 Markdown（可下载/复制），也给结构化字段（供页面渲染与后续二次处理）。
    """
    overview = reports.overview(db, ctx, period, scope)
    sales = reports.sales(db, ctx, period, scope)
    delivery = reports.delivery(db, ctx, period, scope, "ALL")
    members = reports.members(db, ctx, period, scope)
    reviews = reports.reviews(db, ctx, period, scope)

    kpi = {item["label"]: item for item in overview["kpi"]}
    ranking = overview["ranking"]
    themes = reviews["review"]["themes"]

    lines = [
        f"# {scope.text} 运营月报",
        "",
        f"- 统计期间：{period.text}",
        f"- 统计范围：{scope.text}（门店 {len(scope.store_ids)} 家）",
        f"- 口径版本：{reports.METRIC_VERSION}；同比可比门店 {overview['comparable']['count']} 家，"
        f"排除 {overview['comparable']['excluded_count']} 家",
        "",
        "## 一、整体经营",
        f"- 实收 {kpi['实收']['value']:,.0f} 元，同比 {_pct(kpi['实收']['yoy'])}；"
        f"客流 {kpi['客流']['value']:,} 人次，人均 {kpi['人均消费']['value'] or 0:.1f} 元，"
        f"折扣率 {(kpi['折扣率']['value'] or 0) * 100:.1f}%。",
        f"- 预算完成率 {(sales['budget']['completion'] or 0) * 100:.1f}%，时间进度 "
        f"{(sales['budget']['progress'] or 0) * 100:.1f}%，缺口 {sales['budget']['gap'] or 0:,.0f} 元。",
        "",
        "## 二、门店表现",
    ]
    for row in ranking[:3]:
        lines.append(f"- {row['store_name']}：实收 {row['net_amount']:,.0f} 元，同比 {_pct(row['yoy'])}")
    for row in ranking[-3:]:
        lines.append(f"- {row['store_name']}：实收 {row['net_amount']:,.0f} 元，同比 {_pct(row['yoy'])}")

    lines += [
        "",
        "## 三、外卖与毛利",
        f"- 外卖营业额 {delivery['kpi'][0]['value']:,.0f} 元，占比 {(delivery['kpi'][3]['value'] or 0) * 100:.1f}%，"
        f"单量 {delivery['kpi'][1]['value']:,} 单。",
        f"- 毛利率 {(delivery['kpi'][5]['value'] or 0) * 100:.1f}%，扣费后贡献率 "
        f"{(delivery['kpi'][6]['value'] or 0) * 100:.1f}%，成本覆盖率 "
        f"{(delivery['kpi'][7]['value'] or 0) * 100:.1f}%。成本口径待财务确认。",
        "",
        "## 四、会员与口碑",
        f"- 新增会员 {members['kpi'][0]['value']:,} 人，活跃 {members['kpi'][1]['value']:,} 人，"
        f"重点账户消费占比 {(members['kpi'][5]['value'] or 0) * 100:.1f}%。",
        f"- 平均星级 {(reviews['review']['rating'] or 0):.2f}，差评率 "
        f"{(reviews['review']['bad_rate'] or 0) * 100:.1f}%；主要差评主题："
        + "、".join(t["theme"] for t in themes[:3]) + "（AI 归纳，待人工复核）。",
        "",
        "## 五、数据状态",
        f"- 未开通外卖门店 {len(overview['status_flags']['not_applicable_stores'])} 家（不适用）；"
        f"成本待补 {len(overview['status_flags']['pending_cost_stores'])} 家；"
        f"结算缺失 {len(overview['status_flags']['pending_settle_stores'])} 家。",
        f"- 待确认：实收口径、人均分母、预算口径、净销售额与补贴记账、成本与佣金核定。",
        "",
        f"> 本报告由系统按确认口径自动生成，数字可回溯至明细页；生成时间 {period.text}。",
    ]

    _write_audit(db, ctx, period, scope, "生成月报", "all")
    return {
        "markdown": "\n".join(lines),
        "title": f"{scope.text} 运营月报",
        "period": period.text,
        "reference": _reference(period, scope, "报告快照"),
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:+.1f}%"


def _write_audit(db: Session, ctx: UserContext, period: Period, scope: ResolvedScope, question: str, metrics: str) -> None:
    """写 AI 提问/报告审计。"""
    db.add(
        AppQueryAudit(
            user_id=ctx.user_id,
            page="ai",
            action="ai",
            question=question[:500],
            metrics=metrics[:200],
            period_start=period.start,
            period_end=period.end,
        )
    )
    db.commit()


def ask_and_audit(
    db: Session, ctx: UserContext, scope: ResolvedScope, period: Period, question: str
) -> dict:
    """问数并留痕。"""
    result = ask(db, ctx, scope, period, question)
    hit = ",".join([w for w in WHITELIST if w in question]) or "none"
    _write_audit(db, ctx, period, scope, question, hit)
    return result
