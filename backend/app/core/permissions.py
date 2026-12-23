"""角色与权限码。

设计目标：权限判断集中在后端，前端只根据接口返回的能力位渲染，
避免“前端隐藏、后端仍可访问”的假权限。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Role:
    """角色定义。"""

    role_id: str
    role_name: str
    can_view_cost: bool          # 成本、毛利、佣金、配送费
    can_view_member_detail: bool  # 重点会员脱敏明细
    can_export_detail: bool      # 明细导出


ROLES: dict[str, Role] = {
    "exec": Role("exec", "集团管理层", can_view_cost=True, can_view_member_detail=False, can_export_detail=False),
    "mkt": Role("mkt", "市场部", can_view_cost=True, can_view_member_detail=True, can_export_detail=True),
    "brand": Role("brand", "品牌负责人", can_view_cost=True, can_view_member_detail=False, can_export_detail=True),
    "region": Role("region", "区域负责人", can_view_cost=False, can_view_member_detail=False, can_export_detail=True),
    "store": Role("store", "门店店长", can_view_cost=False, can_view_member_detail=False, can_export_detail=True),
    "fin": Role("fin", "财务", can_view_cost=True, can_view_member_detail=False, can_export_detail=True),
    "admin": Role("admin", "数据管理员", can_view_cost=True, can_view_member_detail=False, can_export_detail=False),
}


def get_role(role_id: str | None) -> Role:
    """取角色定义，未知角色回落到 region（区域负责人）只读角色。

    回落到 region 而不是 exec 的原因：region 恰好三项敏感能力全为 False（无成本、无会员明细），
    且不涉及导出明细，属于最保守的可展示角色；若回落到 exec 会把成本和毛利暴露给未知身份。
    注意 region 仍可导出汇总（can_export_detail=True），所以“回落”并不等于完全只读，
    新增角色或调整能力位时需同步复核这一回落语义。
    """
    if role_id and role_id in ROLES:
        return ROLES[role_id]
    return ROLES["region"]
