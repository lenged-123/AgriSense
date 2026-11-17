"""认证与数据范围计算。"""
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode, raise_param
from app.core.security import create_access_token, hash_password, verify_password
from app.core.timeutil import now_iso
from app.models.audit import AuditLog
from app.models.farm import Plot
from app.models.user import User

# 用户名与口令错误、账号不存在、账号停用，统一返回同一提示，防止用户名枚举
_BAD_CREDENTIAL = "用户名或口令错误"


def authenticate(db: Session, username: str, password: str) -> User:
    user = db.query(User).filter(User.username == username).first()
    if user is None or not verify_password(password, user.password_hash):
        raise AppError(ErrorCode.UNAUTHORIZED, _BAD_CREDENTIAL, 401)
    if not user.is_active:
        # 提示与口令错误一致，避免暴露"该账号存在但被停用"
        raise AppError(ErrorCode.UNAUTHORIZED, _BAD_CREDENTIAL, 401)
    user.last_login_at = now_iso()
    db.commit()
    db.refresh(user)
    return user


def login(db: Session, username: str, password: str) -> dict:
    user = authenticate(db, username, password)
    token, expires_in = create_access_token(user.id, user.role)
    return {
        "token": token,
        "expires_in": expires_in,
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "role": user.role,
        },
    }


def visible_plot_ids(db: Session, user: User) -> list[int]:
    """该用户有权访问的地块 ID 列表。

    注意：这只是给前端渲染用的提示，真正的权限判定在 ensure_plot_access。
    """
    query = db.query(Plot.id)
    if user.role not in ("agronomist", "admin"):
        query = query.filter(Plot.owner_user_id == user.id)
    return [row[0] for row in query.all()]


def change_password(db: Session, user: User, old_password: str, new_password: str) -> None:
    """本人修改口令。

    必须先验原口令：令牌泄露时，攻击者拿不到原口令就无法改密接管账号。
    """
    if not verify_password(old_password, user.password_hash):
        raise AppError(ErrorCode.PARAM, "原口令不正确", 400)
    if verify_password(new_password, user.password_hash):
        raise_param("新口令不能与原口令相同")

    user.password_hash = hash_password(new_password)
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.change_password",
            target=f"user:{user.id}",
            result="ok",
            created_at=now_iso(),
        )
    )
    db.commit()
