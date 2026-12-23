"""业务接口：首页、经营、菜品、会员、外卖、口碑、明细、导出、AI。

所有接口统一返回 {code, message, data}；data 内含 meta（期间/范围/口径版本/更新时间）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.params import QueryParams, query_params
from app.core.deps import UserContext, get_context
from app.db.session import get_db
from app.services import ai_service, detail_service, export_service
from app.services import report_service as reports
from app.services.common import resolve_period
from app.services.detail_service import DETAIL_TYPES
from app.services.scope_service import resolve_scope

router = APIRouter()


def _envelope(data: dict) -> dict:
    """统一响应包装。"""
    return {"code": 0, "message": "ok", "data": data}


def _prepare(db: Session, ctx: UserContext, params: QueryParams):
    """统一把筛选参数解析为期间与范围。

    期间解析（resolve_period）与范围解析（resolve_scope）必须在所有接口走同一入口：
    前者决定“以哪天为锚点算本月/上月”，后者决定“行级权限收窄到哪些门店”。
    漏掉任何一步都会出现“同一筛选在不同页面数字不一致”或“越权可见其他品牌”的问题。
    """
    period = resolve_period(params.period, params.start, params.end)
    scope = resolve_scope(db, ctx, params.brand, params.region, params.store)
    return period, scope


# ---------------------------------------------------------------- 首页 / 经营


@router.get("/overview")
def overview(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """首页经营总览。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.overview(db, ctx, period, scope))


@router.get("/sales")
def sales(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """经营与折扣。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.sales(db, ctx, period, scope))


# ---------------------------------------------------------------- 菜品 / 会员


@router.get("/items")
def items(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """菜品与套餐。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.items(db, ctx, period, scope, params.category, params.meal))


@router.get("/members")
def members(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """会员。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.members(db, ctx, period, scope))


# ---------------------------------------------------------------- 外卖 / 口碑


@router.get("/delivery")
def delivery(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """外卖与毛利。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.delivery(db, ctx, period, scope, params.platform))


@router.get("/reviews")
def reviews(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """营销与口碑。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(reports.reviews(db, ctx, period, scope))


# ---------------------------------------------------------------- 明细


@router.get("/details/types")
def detail_types() -> dict:
    """可用明细类型。"""
    return _envelope(DETAIL_TYPES)


@router.get("/details/{detail_type}")
def details(
    detail_type: str,
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """明细查询。重点账户明细需会员明细权限。"""
    period, scope = _prepare(db, ctx, params)
    if detail_type == "key_account" and not ctx.role.can_view_member_detail:
        raise HTTPException(status_code=403, detail="当前角色无重点会员明细权限")
    try:
        data = detail_service.build_detail(
            db, ctx, scope, period, detail_type, params.category, params.meal, params.platform
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    data["meta"] = reports.build_meta(db, ctx, period, scope)
    return _envelope(data)


# ---------------------------------------------------------------- 导出


@router.get("/exports/page")
def export_page(
    page: str = Query(..., description="overview/sales/items/members/delivery/marketing"),
    file_format: str = Query("csv", description="csv/xlsx"),
    approval_no: str = Query("", description="敏感导出或超阈值时需提供审批单号"),
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> Response:
    """页面汇总导出，直接返回文件流。"""
    period, scope = _prepare(db, ctx, params)
    spec = export_service.build_page_spec(
        db, ctx, scope, period, page, params.platform, params.category, params.meal
    )
    try:
        content, file_name, info = export_service.make_file(
            db, ctx, scope, period, spec, file_format, approval_no
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return _file_response(content, file_name, file_format, info, period)


@router.get("/exports/sections")
def export_sections(page: str = Query(..., description="查看某页面可导出的版块列表")) -> dict:
    """返回某页面可单独导出的版块清单（供前端渲染“导出本版块”菜单）。"""
    return _envelope(export_service.list_sections(page))


@router.get("/exports/section")
def export_section(
    page: str = Query(..., description="overview/sales/items/members/delivery/marketing"),
    section: str = Query(..., description="版块 key，见 /exports/sections"),
    file_format: str = Query("csv", description="csv/xlsx"),
    approval_no: str = Query("", description="敏感版块（重点账户明细）或超阈值时需提供审批单号"),
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> Response:
    """版块级导出：只导出页面里的某一张表/一张卡片，直接返回文件流。

    数字与页面同源（走同一个 report service），版块名会写进文件名与审计记录，
    这样拿到的文件能直接对应回页面上的哪一块。
    """
    period, scope = _prepare(db, ctx, params)
    try:
        spec = export_service.build_section_spec(
            db, ctx, scope, period, page, section, params.platform, params.category, params.meal
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        content, file_name, info = export_service.make_file(
            db, ctx, scope, period, spec, file_format, approval_no
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _file_response(content, file_name, file_format, info, period)


def _file_response(content: bytes, file_name: str, file_format: str, info: dict, period) -> Response:
    """组装文件下载响应（中文文件名走 RFC 5987，避免 latin-1 编码报错）。"""
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if file_format == "xlsx"
        else "text/csv; charset=utf-8"
    )
    from urllib.parse import quote

    ascii_name = f"wd_export_{period.start}_{period.end}.{file_format}"
    headers = {
        "Content-Disposition": (
            f"attachment; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(file_name)}"
        ),
        "X-Export-Rows": str(info["row_count"]),
        "X-Audit-Id": str(info["audit_id"]),
    }
    return Response(content=content, media_type=media_type, headers=headers)


# ---------------------------------------------------------------- AI


@router.get("/ai/presets")
def ai_presets() -> dict:
    """预设问题（白名单示例）。"""
    return _envelope(
        [
            "上月哪些店实收下滑，客流和人均各变了多少？",
            "本期外卖各平台表现如何？",
            "毛利率和扣费后贡献率是多少？",
            "本期差评主要集中在哪些主题？",
            "预算完成率和缺口情况",
        ]
    )


@router.post("/ai/ask")
def ai_ask(
    body: dict,
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """自然语言问数。"""
    question = str(body.get("question", "")).strip()
    if not question:
        raise HTTPException(status_code=422, detail="问题不能为空")
    period, scope = _prepare(db, ctx, params)
    return _envelope(ai_service.ask_and_audit(db, ctx, scope, period, question))


@router.post("/ai/report")
def ai_report(
    params: QueryParams = Depends(query_params),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """生成运营月报（Markdown）。"""
    period, scope = _prepare(db, ctx, params)
    return _envelope(ai_service.monthly_report(db, ctx, scope, period))


# ---------------------------------------------------------------- 元数据


@router.get("/freshness")
def freshness(db: Session = Depends(get_db)) -> dict:
    """数据更新时间（按数据域）。"""
    return _envelope(reports.list_freshness(db))
