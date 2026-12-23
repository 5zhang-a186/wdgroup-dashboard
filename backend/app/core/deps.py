"""请求上下文与鉴权依赖。

演示/联调便利：请求头 X-Role 可切换角色（dev 环境）。
正式环境应关闭该回退，只接受 Bearer 令牌。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import Role, get_role
from app.core.security import decode_token
from app.db.session import get_db
from app.models.app_meta import AppUser, AppUserScope


@dataclass(slots=True)
class UserContext:
    """当前请求的用户与权限上下文。"""

    user_id: str
    username: str
    display_name: str
    role: Role
    brand_id: str | None = None
    region_id: str | None = None
    store_id: str | None = None

    @property
    def allowed_stores(self) -> set[str] | None:
        """返回权限允许的门店集合；None 表示不限。"""
        if self.store_id:
            return {self.store_id}
        return None


def _load_user(db: Session, user_id: str) -> UserContext | None:
    """按用户ID装载角色与数据范围。"""
    user = db.execute(select(AppUser).where(AppUser.user_id == user_id, AppUser.active.is_(True))).scalar_one_or_none()
    if user is None:
        return None
    scope = db.execute(select(AppUserScope).where(AppUserScope.user_id == user_id)).scalars().first()
    return UserContext(
        user_id=user.user_id,
        username=user.username,
        display_name=user.display_name or user.username,
        role=get_role(user.role_id),
        brand_id=scope.brand_id if scope else None,
        region_id=scope.region_id if scope else None,
        store_id=scope.store_id if scope else None,
    )


def get_context(
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_role: str | None = Header(default=None, alias="X-Role"),
) -> UserContext:
    """解析当前用户。

    优先级：Bearer 令牌 > dev 环境的 X-Role 演示账号 > 默认集团管理层。

    安全边界（改动前务必确认）：
    - 只有 env 为 dev/test 时才接受 X-Role 请求头；生产环境若拿不到 Bearer 令牌直接 401，
      不允许匿名访问，防止演示用的“角色切换”被误带到线上。
    - 携带了 Bearer 但解析失败/用户已停用时一律 401，不再回退到演示账号，
      避免“过期令牌 + 演示回退”绕开真实权限。
    - 演示账号在库中不存在时会退化为匿名 UserContext（仅带角色、无数据范围），
      这一分支只用于本地无种子数据时让页面能打开，线上不可达。
    """
    if authorization and authorization.lower().startswith("bearer "):
        payload = decode_token(authorization.split(" ", 1)[1])
        if payload is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期，请重新登录")
        ctx = _load_user(db, str(payload.get("sub", "")))
        if ctx is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在或已停用")
        return ctx

    # 开发环境回退：允许通过请求头切换演示角色
    if settings.env in ("dev", "test"):
        role_id = x_role or "exec"
        demo_user = f"U_{role_id.upper()}"
        ctx = _load_user(db, demo_user)
        if ctx:
            return ctx
        return UserContext(user_id="anonymous", username="anonymous", display_name="演示账号", role=get_role(role_id))

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录")


def require_cost(ctx: UserContext = Depends(get_context)) -> UserContext:
    """需要查看成本/毛利/佣金的能力。"""
    if not ctx.role.can_view_cost:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前角色无成本与毛利查看权限")
    return ctx


def require_member_detail(ctx: UserContext = Depends(get_context)) -> UserContext:
    """需要查看重点会员明细的能力。"""
    if not ctx.role.can_view_member_detail:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前角色无重点会员明细权限")
    return ctx
