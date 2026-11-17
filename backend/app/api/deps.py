"""FastAPI 依赖：认证、角色校验、设备认证、地块数据权限。"""
from typing import Annotated

import jwt
from fastapi import Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode, raise_forbidden, raise_unauthorized
from app.core.security import decode_token, hash_device_key
from app.db.session import get_db
from app.models.device import Device
from app.models.farm import Plot
from app.models.user import User

DbSession = Annotated[Session, Depends(get_db)]


def get_current_user(
    db: DbSession,
    authorization: Annotated[str | None, Header()] = None,
    token: Annotated[str | None, Query()] = None,
) -> User:
    """支持两种携带方式：Authorization 头（常规接口）与 ?token=（图片等无法带头的场景）。

    query token 会出现在访问日志里，因此仅用于 <img> 这类无法自定义头的请求，
    生产环境应改为短期签名 URL。
    """
    raw: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1].strip()
    elif token:
        raw = token.strip()

    if not raw:
        raise_unauthorized()
    try:
        payload = decode_token(raw)
    except jwt.PyJWTError:
        raise_unauthorized()
    try:
        user_id = int(payload.get("sub", 0))
    except (TypeError, ValueError):
        raise_unauthorized()
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise_unauthorized("账号不存在或已停用")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: str):
    """路由级角色限制。用法：Depends(require_roles('admin'))"""

    def _dep(user: CurrentUser) -> User:
        if user.role not in roles:
            raise_forbidden("当前角色无权执行该操作")
        return user

    return _dep


def get_device(
    db: DbSession,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
) -> Device:
    """设备认证。密钥只存摘要，比对摘要而非明文。"""
    if not x_device_key:
        raise AppError(ErrorCode.DEVICE_KEY_INVALID, "缺少设备密钥", 401)
    digest = hash_device_key(x_device_key.strip())
    device = db.query(Device).filter(Device.key_hash == digest).first()
    if device is None:
        raise AppError(ErrorCode.DEVICE_KEY_INVALID, "device key invalid", 401)
    if device.status == "disabled":
        raise AppError(ErrorCode.DEVICE_KEY_INVALID, "设备已停用", 401)
    return device


CurrentDevice = Annotated[Device, Depends(get_device)]


def ensure_plot_access(user: User, plot: Plot) -> None:
    """数据范围校验。农户仅限自有地块，农技员与管理员不限。

    注意：这是服务端硬校验，前端隐藏菜单不构成权限手段。
    """
    if user.role in ("agronomist", "admin"):
        return
    if plot.owner_user_id != user.id:
        raise_forbidden()
