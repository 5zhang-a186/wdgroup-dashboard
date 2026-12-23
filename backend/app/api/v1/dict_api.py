"""字典接口：品牌、区域、门店、平台、期间、角色能力。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import UserContext, get_context
from app.core.permissions import ROLES
from app.db.session import get_db
from app.models.dim import DimBrand, DimPlatform, DimRegion
from app.services.aggregation import load_store_map
from app.services.common import data_cutoff
from app.services.scope_service import resolve_scope

router = APIRouter(tags=["dict"])


@router.get("/filters")
def get_filters(ctx: UserContext = Depends(get_context), db: Session = Depends(get_db)) -> dict:
    """返回前端筛选器所需的字典，门店按权限收窄。"""
    brands = db.execute(select(DimBrand).order_by(DimBrand.sort_no)).scalars().all()
    regions = db.execute(select(DimRegion).order_by(DimRegion.sort_no)).scalars().all()
    platforms = db.execute(select(DimPlatform)).scalars().all()
    scope = resolve_scope(db, ctx)

    return {
        "code": 0,
        "data": {
            "brands": [
                {"id": b.brand_id, "name": b.brand_name, "name_en": b.brand_name_en, "color": b.color}
                for b in brands
            ],
            "regions": [{"id": r.region_id, "name": r.region_name} for r in regions],
            "stores": [
                {
                    "id": s["store_id"],
                    "name": s["store_name"],
                    "brand_id": s["brand_id"],
                    "region_id": s["region_id"],
                    # 商户中心 8 位店铺ID（对账/导入外部导出文件用）；禁用门店被遮挡时为 None
                    "mch_store_id": s["mch_store_id"],
                    "status": s["status"],
                    "delivery_enabled": s["delivery_enabled"],
                    "open_date": s["open_date"].strftime("%Y-%m-%d") if s["open_date"] else None,
                    "close_date": s["close_date"].strftime("%Y-%m-%d") if s["close_date"] else None,
                }
                for s in load_store_map(db).values()
            ],
            "platforms": [{"id": p.platform_id, "name": p.platform_name} for p in platforms],
            "periods": [
                {"id": "month", "name": "本月"},
                {"id": "last_month", "name": "上月"},
                {"id": "year", "name": "本年"},
                {"id": "last30", "name": "近 30 天"},
                {"id": "week", "name": "本周"},
                {"id": "custom", "name": "自定义区间"},
            ],
            "data_cutoff": data_cutoff().strftime("%Y-%m-%d"),
            "role": {"id": ctx.role.role_id, "name": ctx.role.role_name},
            "capabilities": {
                "view_cost": ctx.role.can_view_cost,
                "view_member_detail": ctx.role.can_view_member_detail,
                "export_detail": ctx.role.can_export_detail,
            },
            "scope": {
                "brand": scope.brand,
                "region": scope.region,
                "store": scope.store,
                "store_count": len(scope.store_ids),
                "restricted": scope.restricted,
            },
        },
        "message": "ok",
    }


@router.get("/roles")
def list_roles() -> dict:
    """演示用角色列表（正式环境应由登录接口返回）。"""
    return {
        "code": 0,
        "data": [{"id": r.role_id, "name": r.role_name} for r in ROLES.values()],
        "message": "ok",
    }


@router.get("/metrics")
def list_metrics(db: Session = Depends(get_db)) -> dict:
    """指标字典（口径说明页数据来源）。"""
    from app.models.app_meta import MetaMetricDef

    rows = db.execute(select(MetaMetricDef).order_by(MetaMetricDef.metric_code)).scalars().all()
    return {
        "code": 0,
        "data": [
            {
                "metric_code": m.metric_code,
                "metric_name": m.metric_name,
                "formula": m.formula,
                "numerator": m.numerator,
                "denominator": m.denominator,
                "unit": m.unit,
                "grain": m.grain,
                "source": m.source,
                "refresh": m.refresh,
                "missing_rule": m.missing_rule,
                "status": m.status,
                "version": m.version,
            }
            for m in rows
        ],
        "message": "ok",
    }
