"""通用工具：期间解析、范围解析、比率与日期计算。

约定：
- 比率一律由“汇总后的分子 / 汇总后的分母”计算，禁止对门店比率取平均。
- 分母为 0 或空时返回 None，由接口层输出“—”。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.core.config import settings

DATE_FMT = "%Y-%m-%d"


def parse_date(value: str | None, default: date | None = None) -> date | None:
    """解析 YYYY-MM-DD。"""
    if not value:
        return default
    return datetime.strptime(value, DATE_FMT).date()


def data_cutoff() -> date:
    """当前数据截止日（看板所有相对期间的锚点）。

    取值顺序：
    1. 优先取事实表里最新的营业日期 —— 导入一份新数据后，截止日必须跟着前移，
       否则页面「本月/近30天」区间仍停在旧截止日，导入的新数据永远看不见；
    2. 事实表为空时退回配置值（演示数据量少/初次启动场景），
       保证空库也能正常解析期间而不报错。
    注意：这里只读「营业日事实表」的最新日期，因为它是所有相对期间的主锚点；
    若未来有更晚的外卖/会员数据而营业日尚未到，仍以营业日为准，避免区间错位。
    """
    from sqlalchemy import func, select

    from app.db.session import SessionLocal
    from app.models.fact import FactSalesDaily

    db = SessionLocal()
    try:
        latest = db.execute(select(func.max(FactSalesDaily.biz_date))).scalar_one_or_none()
    finally:
        db.close()
    if latest:
        return latest
    return parse_date(settings.data_cutoff, date(2026, 12, 21))  # type: ignore[arg-type]


def shift_month(month: str, delta: int) -> str:
    """YYYY-MM 平移若干月。"""
    year, mon = int(month[:4]), int(month[5:7])
    total = year * 12 + (mon - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def month_start(month: str) -> date:
    return date(int(month[:4]), int(month[5:7]), 1)


def month_end(month: str) -> date:
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, calendar.monthrange(year, mon)[1])


def months_between(start: date, end: date) -> list[str]:
    """返回区间覆盖的月份列表（含首尾）。"""
    result, cursor = [], start.replace(day=1)
    while cursor <= end:
        result.append(cursor.strftime("%Y-%m"))
        cursor = (cursor.replace(day=1) + timedelta(days=32)).replace(day=1)
    return result


@dataclass(slots=True)
class Period:
    """统计期间。"""

    start: date
    end: date
    label: str = ""

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def text(self) -> str:
        return f"{self.start.strftime(DATE_FMT)}~{self.end.strftime(DATE_FMT)}"

    def previous(self) -> "Period":
        """环比：上一个等长区间。"""
        prev_end = self.start - timedelta(days=1)
        return Period(prev_end - timedelta(days=self.days - 1), prev_end, "环比区间")

    def previous_year(self) -> "Period":
        """同比：去年同区间。"""
        return Period(
            self.start.replace(year=self.start.year - 1),
            self.end.replace(year=self.end.year - 1),
            "同比区间",
        )


def resolve_period(period: str | None, start: str | None, end: str | None) -> Period:
    """把前端选择的期间解析为具体区间。

    period 取值：month(本月) / last_month(上月) / year(本年) / last30(近30天)
                / week(本周) / custom(自定义，需传 start、end)

    所有相对区间都以 data_cutoff()（数据截止日）为锚点，而不是系统当天：
    演示数据或 T+1 同步尚未到达当天时，以当天为锚会得到“本月只有 1 天数据”而导致同比/环比失真。
    custom 缺 start 或 end、或日期无法解析时，会静默回退到“本月”，不抛异常。
    """
    cutoff = data_cutoff()
    if period == "custom" and start and end:
        s, e = parse_date(start), parse_date(end)
        if s and e:
            if s > e:  # 容错：起止颠倒时自动交换
                s, e = e, s
            return Period(s, e, "自定义区间")

    if period == "last_month":
        last = shift_month(cutoff.strftime("%Y-%m"), -1)
        return Period(month_start(last), month_end(last), "上月")
    if period == "year":
        return Period(date(cutoff.year, 1, 1), cutoff, "本年")
    if period == "last30":
        return Period(cutoff - timedelta(days=29), cutoff, "近30天")
    if period == "week":
        monday = cutoff - timedelta(days=cutoff.weekday())
        return Period(monday, cutoff, "本周")
    # 默认：本月
    return Period(month_start(cutoff.strftime("%Y-%m")), cutoff, "本月")


@dataclass(slots=True)
class Scope:
    """数据范围（行级权限 + 页面筛选的合并结果）。"""

    brand: str = "ALL"
    region: str = "ALL"
    store: str = "ALL"
    allowed_store_ids: set[str] = field(default_factory=set)

    def text(self, brand_names: dict[str, str], region_names: dict[str, str], store_names: dict[str, str]) -> str:
        parts = [
            "四品牌" if self.brand == "ALL" else brand_names.get(self.brand, self.brand),
            "全部区域" if self.region == "ALL" else region_names.get(self.region, self.region),
            "全部门店" if self.store == "ALL" else store_names.get(self.store, self.store),
        ]
        return " · ".join(parts)


def ratio(numerator: float | None, denominator: float | None) -> float | None:
    """比率计算：分母为 0/空返回 None（页面显示“—”）。"""
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def round_money(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def round_ratio(value: float | None, digits: int = 4) -> float | None:
    """比率保留 4 位小数（前端按 1 位百分数展示）。"""
    return None if value is None else round(float(value), digits)


def growth(current: float | None, baseline: float | None) -> float | None:
    """同比/环比增长率；基期为 0 或空返回 None。"""
    if current is None or baseline in (None, 0):
        return None
    return (current - baseline) / baseline


def delta_pp(current: float | None, baseline: float | None) -> float | None:
    """百分点差（percentage point）：比率型指标的同比/环比变化量。

    为什么比率型指标不能直接用 growth：毛利率从 60% 到 63% 若按增长率算会得到 +5%，
    容易被误解为“毛利率提升了 5 个点”，实际只提升了 3 个点。行业惯例是直接相减并
    以“pp/百分点”标注；前端按 is_pp=True 渲染为 +3.0pp。任一值为空则返回 None。
    """
    if current is None or baseline is None:
        return None
    return current - baseline
