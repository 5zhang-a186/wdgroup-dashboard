"""公共查询参数。

前端所有页面共用同一套筛选参数，后端统一解析，避免各接口参数不一致。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Query


@dataclass(slots=True)
class QueryParams:
    """统一筛选参数。"""

    period: str
    start: str | None
    end: str | None
    brand: str
    region: str
    store: str
    platform: str
    category: str
    meal: str


def query_params(
    period: str = Query("month", description="month/last_month/year/last30/week/custom"),
    start: str | None = Query(None, description="自定义开始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="自定义结束日期 YYYY-MM-DD"),
    brand: str = Query("ALL"),
    region: str = Query("ALL"),
    store: str = Query("ALL"),
    platform: str = Query("ALL"),
    category: str = Query("ALL", description="商品分类（套餐档位/品类）"),
    meal: str = Query("ALL", description="餐段：午市/晚市"),
) -> QueryParams:
    """收集筛选参数。

    “ALL” 是本系统统一的“不限”占位值，不做成 Optional，前端就不用区分“没传”和“选了全部”两种情况。
    这些参数只表示用户意图，最终可见门店集合必须再经 resolve_scope 与权限合并，
    任何接口都不得直接把这里的 brand/region/store 当过滤条件使用。
    """
    return QueryParams(period, start, end, brand, region, store, platform, category, meal)
