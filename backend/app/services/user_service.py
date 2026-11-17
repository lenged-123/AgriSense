"""用户管理业务逻辑（仅管理员）。

三条防自锁规则，避免把系统管死：
1. 管理员不能停用自己的账号；
2. 管理员不能修改自己的角色；
3. 任何会使"启用中的管理员数量归零"的操作都被拒绝。
"""
import json
import logging

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode, raise_forbidden, raise_not_found, raise_param
from app.core.security import hash_password
from app.core.timeutil import now_iso
from app.models.audit import AuditLog
from app.models.farm import Plot
from app.models.user import User
from app.schemas.user import UserCreateIn, UserUpdateIn

logger = logging.getLogger(__name__)

ROLE_CN = {"farmer": "农户", "agronomist": "农技员", "admin": "管理员"}


def _audit(db: Session, operator: User | None, action: str, target: str, detail: dict) -> None:
    db.add(
        AuditLog(
            user_id=operator.id if operator else None,
            action=action,
            target=target,
            detail=json.dumps(detail, ensure_ascii=False),
            result="ok",
            created_at=now_iso(),
        )
    )


def _plot_count(db: Session, user_id: int) -> int:
    return db.query(Plot).filter(Plot.owner_user_id == user_id).count()


def serialize(db: Session, user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "role_cn": ROLE_CN.get(user.role, user.role),
        "status": user.status,
        "is_active": user.status == 1,
        "plot_count": _plot_count(db, user.id),
        "last_login_at": user.last_login_at,
        "created_at": user.created_at,
    }


def list_users(db: Session, keyword: str | None = None) -> list[dict]:
    query = db.query(User).order_by(User.id)
    if keyword:
        like = f"%{keyword.strip()}%"
        query = query.filter(
            (User.username.like(like)) | (User.display_name.like(like))
        )
    return [serialize(db, u) for u in query.all()]


def create_user(db: Session, payload: UserCreateIn, operator: User) -> dict:
    if db.query(User).filter(User.username == payload.username).first() is not None:
        raise_param(f"用户名 {payload.username} 已被占用")

    target_plot = None
    previous_owner = None
    if payload.plot_id is not None:
        target_plot = db.get(Plot, payload.plot_id)
        if target_plot is None:
            raise_not_found("指定地块不存在")
        if target_plot.owner_user_id is not None:
            previous_owner = db.get(User, target_plot.owner_user_id)

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        display_name=(payload.display_name or "").strip() or payload.username,
        role=payload.role,
        status=1,
        created_at=now_iso(),
    )
    db.add(user)
    db.flush()

    transferred_from = None
    if target_plot is not None:
        transferred_from = previous_owner.display_name if previous_owner else None
        target_plot.owner_user_id = user.id

    _audit(
        db,
        operator,
        "user.create",
        f"user:{user.id}",
        {
            "username": user.username,
            "role": user.role,
            "bound_plot": payload.plot_id,
            "transferred_from": transferred_from,
        },
    )
    db.commit()
    db.refresh(user)

    data = serialize(db, user)
    data["bound_plot_id"] = payload.plot_id
    data["transferred_from"] = transferred_from
    return data


def update_user(db: Session, user_id: int, payload: UserUpdateIn, operator: User) -> dict:
    user = db.get(User, user_id)
    if user is None:
        raise_not_found("用户不存在")

    changes: dict = {}

    if payload.display_name is not None:
        changes["display_name"] = [user.display_name, payload.display_name]
        user.display_name = payload.display_name.strip() or user.username

    if payload.role is not None and payload.role != user.role:
        if user.id == operator.id:
            raise_forbidden("不能修改自己的角色")
        # 若目标原本是启用中的管理员，改角色后需保证仍有其他启用管理员
        if user.role == "admin" and user.status == 1:
            _ensure_other_admin(db, user.id, "该用户是唯一启用中的管理员，不能变更其角色")
        changes["role"] = [user.role, payload.role]
        user.role = payload.role

    if payload.status is not None and payload.status != user.status:
        if user.id == operator.id:
            raise_forbidden("不能停用自己的账号")
        if payload.status == 0 and user.role == "admin" and user.status == 1:
            _ensure_other_admin(db, user.id, "该用户是唯一启用中的管理员，不能停用")
        changes["status"] = [user.status, payload.status]
        user.status = payload.status

    if not changes:
        return serialize(db, user)

    _audit(db, operator, "user.update", f"user:{user.id}", changes)
    db.commit()
    db.refresh(user)
    return serialize(db, user)


def _ensure_other_admin(db: Session, exclude_id: int, message: str) -> None:
    others = (
        db.query(User)
        .filter(User.role == "admin", User.status == 1, User.id != exclude_id)
        .count()
    )
    if others == 0:
        raise_param(message)


def reset_password(db: Session, user_id: int, new_password: str, operator: User) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise_not_found("用户不存在")
    user.password_hash = hash_password(new_password)
    _audit(db, operator, "user.reset_password", f"user:{user.id}", {"username": user.username})
    db.commit()


def set_plot_owner(db: Session, plot_id: int, user_id: int | None, operator: User) -> dict:
    """把地块划给某个用户，或收回（user_id=None）。"""
    plot = db.get(Plot, plot_id)
    if plot is None:
        raise_not_found("地块不存在")

    previous = None
    if user_id is not None:
        user = db.get(User, user_id)
        if user is None:
            raise_not_found("用户不存在")
        if user.role != "farmer":
            raise_param("只有农户角色可以持有地块")
    if plot.owner_user_id is not None:
        prev_user = db.get(User, plot.owner_user_id)
        previous = prev_user.display_name if prev_user else None

    plot.owner_user_id = user_id
    _audit(
        db,
        operator,
        "plot.assign",
        f"plot:{plot.id}",
        {"from": previous, "to_user_id": user_id},
    )
    db.commit()
    return {"plot_id": plot.id, "code": plot.code, "owner_user_id": user_id, "previous_owner": previous}


def delete_guard(user: User) -> None:
    """保留位：本项目只停用不物理删除，避免历史数据里的 created_by 悬空。"""
    if user.role == "admin":
        raise AppError(ErrorCode.FORBIDDEN, "管理员账号不可删除，请改用停用", 403)
