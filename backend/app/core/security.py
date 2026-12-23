"""鉴权与密码工具。

为减少部署依赖，未引入 python-jose / passlib：
- 令牌：HMAC-SHA256 签名的轻量 JWT 结构（header.payload.signature），仅本系统校验。
- 密码：标准库 pbkdf2_hmac + 随机盐。

生产若需对接集团 SSO，可替换 issue_token / decode_token 的实现，接口层无需改动。
"""

import base64
import hashlib
import hmac
import json
import secrets
import time

from app.core.config import settings


def _b64encode(raw: bytes) -> str:
    """URL 安全的 base64 编码，去掉尾部等号。"""
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    """补回等号后解码。"""
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def hash_password(password: str, salt: str | None = None) -> str:
    """生成 pbkdf2_sha256 哈希，格式：pbkdf2_sha256$迭代次数$盐$哈希。

    迭代次数与盐随哈希一起存入字符串，校验时按存储值还原参数，
    因此后续调高迭代次数不会让存量密码全部失效；salt 参数仅用于测试固定向量。
    """
    salt = salt or secrets.token_hex(8)
    iterations = 120_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码。"""
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
        return hmac.compare_digest(calc.hex(), digest)
    except (ValueError, TypeError):
        return False


def issue_token(payload: dict, expire_minutes: int | None = None) -> str:
    """签发令牌，payload 至少包含 sub（用户ID）与 role。

    注意：role 只是给前端展示用的提示值，解码后服务端仍以数据库中的用户角色为准（_load_user），
    因此令牌里的 role 被篡改不会提权（但签名本身仍会被校验拦下）。
    """
    expire = int(time.time()) + (expire_minutes or settings.jwt_expire_minutes) * 60
    body = {**payload, "exp": expire}
    header = _b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload_b64 = _b64encode(json.dumps(body, ensure_ascii=False).encode())
    signing_input = f"{header}.{payload_b64}".encode()
    signature = hmac.new(settings.jwt_secret.encode(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload_b64}.{_b64encode(signature)}"


def decode_token(token: str) -> dict | None:
    """校验并解析令牌，失败返回 None。

    所有失败（分段错误、签名不匹配、过期、非 JSON）都统一返回 None，由调用方转成 401，
    不向客户端区分具体原因，避免暴露“签名有效但已过期”之类的探测信息。
    签名比较使用 compare_digest 以抵御时序攻击；exp 用 0 兜底，缺失 exp 的令牌视为已过期。
    """
    try:
        header, payload_b64, sig = token.split(".")
        signing_input = f"{header}.{payload_b64}".encode()
        expected = hmac.new(settings.jwt_secret.encode(), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(sig)):
            return None
        payload = json.loads(_b64decode(payload_b64))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except (ValueError, json.JSONDecodeError):
        return None
