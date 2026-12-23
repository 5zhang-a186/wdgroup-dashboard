"""路由汇总。"""

from fastapi import APIRouter

from app.api.v1 import auth_api, business_api, dict_api, import_api

api_router = APIRouter()
api_router.include_router(auth_api.router, prefix="/auth")
api_router.include_router(dict_api.router)
api_router.include_router(business_api.router)
api_router.include_router(import_api.router)
