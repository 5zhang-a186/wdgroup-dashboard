"""登录与用户信息接口。

演示环境预置了 6 个角色账号，密码统一为 demo1234；
正式环境应改为对接集团账号（LDAP/SSO），并关闭演示账号。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import UserContext, get_context
from app.core.security import issue_token, verify_password
from app.db.session import get_db
from app.models.app_meta import AppUser, AppUserScope

router = APIRouter(tags=["auth"])


@router.post("/login")
def login(body: dict, db: Session = Depends(get_db)) -> dict:
    """账号密码登录，返回令牌与角色信息。"""
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    if not username or not password:
        raise HTTPException(status_code=422, detail="请输入账号与密码")

    user = db.execute(select(AppUser).where(AppUser.username == username)).scalar_one_or_none()
    if user is None or not user.active or not verify_password(password, user.password_hash):
        raise HTTPException(status_code=401, detail="账号或密码错误")

    token = issue_token({"sub": user.user_id, "role": user.role_id})
    scope = db.execute(select(AppUserScope).where(AppUserScope.user_id == user.user_id)).scalars().first()
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "token": token,
            "user": {
                "user_id": user.user_id,
                "username": user.username,
                "display_name": user.display_name,
                "role_id": user.role_id,
                "scope": {
                    "brand_id": scope.brand_id if scope else None,
                    "region_id": scope.region_id if scope else None,
                    "store_id": scope.store_id if scope else None,
                },
            },
        },
    }


@router.get("/me")
def me(ctx: UserContext = Depends(get_context)) -> dict:
    """当前登录信息。"""
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "user_id": ctx.user_id,
            "username": ctx.username,
            "display_name": ctx.display_name,
            "role": {
                "id": ctx.role.role_id,
                "name": ctx.role.role_name,
                "can_view_cost": ctx.role.can_view_cost,
                "can_view_member_detail": ctx.role.can_view_member_detail,
                "can_export_detail": ctx.role.can_export_detail,
            },
            "scope": {"brand_id": ctx.brand_id, "region_id": ctx.region_id, "store_id": ctx.store_id},
        },
    }


@router.get("/demo-users")
def demo_users(db: Session = Depends(get_db)) -> dict:
    """演示账号列表（仅 dev/test 环境返回）。"""
    if settings.env not in ("dev", "test"):
        raise HTTPException(status_code=404, detail="Not Found")
    users = db.execute(select(AppUser).order_by(AppUser.user_id)).scalars().all()
    return {
        "code": 0,
        "message": "ok",
        "data": [
            {"user_id": u.user_id, "username": u.username, "display_name": u.display_name, "role_id": u.role_id}
            for u in users
        ],
    }
