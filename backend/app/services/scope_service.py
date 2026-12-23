"""范围解析：把“角色权限”与“页面筛选”合并成一个可查询的门店集合。

规则：
- 权限优先：用户只能看到授权范围内的门店，前端传了越权门店会被自动收窄。
- 品牌/区域/门店筛选在权限范围内继续生效。
- 返回的 effective_* 是最终生效值，前端据此渲染筛选器与提示。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.deps import UserContext
from app.services.aggregation import filter_store_ids, load_store_map


@dataclass(slots=True)
class ResolvedScope:
    """解析后的范围。"""

    store_ids: list[str]
    stores: dict[str, dict]
    brand: str
    region: str
    store: str
    restricted: bool  # 是否因权限被收窄

    @property
    def text(self) -> str:
        brand_names = {v["brand_id"]: v["brand_name"] for v in self.stores.values()}
        region_names = {v["region_id"]: v["region_name"] for v in self.stores.values()}
        store_names = {v["store_id"]: v["store_name"] for v in self.stores.values()}
        brand = "四品牌" if self.brand == "ALL" else brand_names.get(self.brand, self.brand)
        region = "全部区域" if self.region == "ALL" else region_names.get(self.region, self.region)
        store = "全部门店" if self.store == "ALL" else store_names.get(self.store, self.store)
        return f"{brand} · {region} · {store}"


def resolve_scope(
    db: Session,
    ctx: UserContext,
    brand: str = "ALL",
    region: str = "ALL",
    store: str = "ALL",
) -> ResolvedScope:
    """合并权限与筛选，返回可安全查询的门店集合。

    这是全站唯一的行级权限收口点：所有报表/明细/导出/AI 问答都必须经由本函数拿到 store_ids，
    禁止在业务代码里直接用前端传入的 brand/region/store 拼查询条件。
    规则是“权限覆盖筛选”而非拒绝：受限账号即使传入其他品牌/区域/门店参数，
    也会被强制改写成自己可见的范围（restricted=True），前端据此提示“已按权限收窄”。
    若权限范围内没有任何门店，store_ids 为空列表，调用方应直接返回空结果而不是回退成全量查询。
    """
    stores = load_store_map(db)

    # 1) 先按权限收窄品牌/区域/门店
    if ctx.brand_id:
        brand = ctx.brand_id
    if ctx.region_id:
        region = ctx.region_id
    if ctx.store_id:
        store = ctx.store_id

    # 2) 权限允许集合（当前仅门店级做强约束；品牌/区域通过上面的覆盖实现）
    # 注意 allowed 必须用“权限”维度构造，而不是上面已被筛选值覆盖过的 brand/region，
    # 否则受限账号在权限范围内再选品牌/区域时，allowed 会被收成子集而查不到数据。
    allowed: set[str] | None = None
    if ctx.store_id:
        allowed = {ctx.store_id}
    elif ctx.brand_id or ctx.region_id:
        allowed = set(
            filter_store_ids(
                stores,
                brand=ctx.brand_id or "ALL",
                region=ctx.region_id or "ALL",
                store="ALL",
                allowed=None,
            )
        )

    store_ids = filter_store_ids(stores, brand=brand, region=region, store=store, allowed=allowed)
    restricted = bool(ctx.brand_id or ctx.region_id or ctx.store_id)
    return ResolvedScope(
        store_ids=store_ids,
        stores=stores,
        brand=brand,
        region=region,
        store=store,
        restricted=restricted,
    )
