"""数据导入 API：模板下载、校验预览、提交入库、导入记录。

人工导入的数据与系统后台数据合并进同一张事实表，写入后所有看板指标都会自动重算，
因此这里不做“导入后手动触发重算”的动作。
权限：只有市场部、财务、管理员可以导入（见 _require_import_permission）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.deps import UserContext, get_context
from app.db.session import get_db
from app.services import import_service

router = APIRouter(prefix="/imports", tags=["导入"])

# 有导入权限的角色：市场部、财务、管理员
IMPORT_ROLES = {"mkt", "fin", "admin"}


def _require_import_permission(ctx: UserContext) -> None:
    """无导入权限的角色直接 403。"""
    if ctx.role.role_id not in IMPORT_ROLES:
        raise HTTPException(status_code=403, detail="当前角色无数据导入权限（仅市场部/财务/管理员）")


def _envelope(data) -> dict:
    """统一响应外壳（与其它接口保持一致）。"""
    return {"code": 0, "message": "ok", "data": data}


@router.get("/templates")
def templates() -> dict:
    """导入模板清单（含每列说明与示例）。"""
    return _envelope(import_service.list_templates())


@router.get("/templates/{code}/file")
def template_file(code: str, format: str = "csv"):
    """下载模板文件（表头 + 示例行）。

    format=csv（默认）或 xlsx；两者内容一致，用户可按习惯选择 Excel 或 CSV 填写。
    """
    if code not in import_service.TEMPLATES:
        raise HTTPException(status_code=404, detail=f"未知导入模板：{code}")
    template = import_service.TEMPLATES[code]
    from urllib.parse import quote
    from fastapi.responses import Response

    fmt = (format or "csv").lower()
    if fmt == "xlsx":
        content = import_service.template_xlsx(code)
        file_name = f"WD导入模板_{template.name}.xlsx"
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "csv":
        content = import_service.template_csv(code)
        file_name = f"WD导入模板_{template.name}.csv"
        media_type = "text/csv; charset=utf-8"
    else:
        raise HTTPException(status_code=400, detail="模板格式仅支持 csv 或 xlsx")

    headers = {
        "Content-Disposition": (
            f"attachment; filename=\"wd_template_{code}.{fmt}\"; "
            f"filename*=UTF-8''{quote(file_name)}"
        )
    }
    return Response(content=content, media_type=media_type, headers=headers)


@router.post("/preview")
async def preview(
    template_code: str = Form(...),
    file: UploadFile = File(...),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """校验预览：只解析校验，不入库。"""
    _require_import_permission(ctx)
    content = await file.read()
    try:
        result = import_service.preview_import(db, template_code, file.filename or "", content)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _envelope(result)


@router.post("/submit")
async def submit(
    template_code: str = Form(...),
    file: UploadFile = File(...),
    ctx: UserContext = Depends(get_context),
    db: Session = Depends(get_db),
) -> dict:
    """提交入库：校验通过的行写入，失败行跳过并返回逐行错误。"""
    _require_import_permission(ctx)
    content = await file.read()
    try:
        result = import_service.submit_import(db, ctx, template_code, file.filename or "", content)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _envelope(result)


@router.get("/batches")
def batches(ctx: UserContext = Depends(get_context), db: Session = Depends(get_db)) -> dict:
    """最近导入批次记录。"""
    return _envelope(import_service.list_batches(db))


@router.post("/clear")
def clear_data(ctx: UserContext = Depends(get_context), db: Session = Depends(get_db)) -> dict:
    """清空全部事实数据与状态（保留维表、账号、角色）。

    给“导入一份数据看变化”的验证场景用：清空后看板数字归零，再导入即可看到变化。
    属于破坏性操作，权限与导入一致（仅市场部/财务/管理员），前端需二次确认。
    """
    _require_import_permission(ctx)
    result = import_service.clear_data(db)
    return _envelope(result)
