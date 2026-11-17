"""口令哈希、JWT 签发校验、设备密钥。

注意：不使用 passlib —— Python 3.13 移除了 crypt 模块，passlib 1.7.x 导入即崩。
直接用 bcrypt 库调用底层 API，行为等价且无兼容风险。
"""
import hashlib
import secrets
from datetime import timedelta
from typing import Any

import bcrypt
import jwt

from app.core.config import settings
from app.core.timeutil import now

ALGORITHM = "HS256"
# bcrypt 只处理前 72 字节，bcrypt 4.x 对超长输入直接抛 ValueError，这里显式截断
_BCRYPT_MAX_BYTES = 72


def hash_password(raw: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise ValueError("口令不能为空")
    return bcrypt.hashpw(
        raw.encode("utf-8")[:_BCRYPT_MAX_BYTES], bcrypt.gensalt()
    ).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    if not raw or not hashed:
        return False
    try:
        return bcrypt.checkpw(
            raw.encode("utf-8")[:_BCRYPT_MAX_BYTES], hashed.encode("utf-8")
        )
    except (ValueError, TypeError):
        # 哈希格式损坏时不抛异常，按校验失败处理
        return False


def create_access_token(user_id: int, role: str) -> tuple[str, int]:
    """返回 (token, expires_in_seconds)。"""
    expires_in = settings.token_expire_hours * 3600
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": int(now().timestamp()),
        "exp": int((now() + timedelta(seconds=expires_in)).timestamp()),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)
    return token, expires_in


def decode_token(token: str) -> dict[str, Any]:
    """解析失败会抛 jwt.PyJWTError，由调用方转成业务错误码。"""
    return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])


def hash_device_key(key: str) -> str:
    """设备密钥只存摘要，明文仅在创建时展示一次。"""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def generate_device_key() -> str:
    return secrets.token_hex(16)


def mask_key(key: str | None) -> str:
    """日志与界面展示用，只露首尾。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}****{key[-4:]}"
