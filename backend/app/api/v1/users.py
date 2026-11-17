"""用户管理接口。全部要求管理员角色。"""
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, require_roles
from app.core.errors import ok
from app.models.user import User
from app.schemas.user import PasswordResetIn, UserCreateIn, UserUpdateIn
from app.services import user_service

router = APIRouter(prefix="/users", tags=["users"])

AdminUser = Annotated[User, Depends(require_roles("admin"))]


@router.get("")
def list_users(
    operator: AdminUser,
    db: DbSession,
    keyword: str | None = Query(default=None, max_length=32),
) -> dict:
    items = user_service.list_users(db, keyword)
    return ok({"items": items, "total": len(items)})


@router.post("")
def create_user(payload: UserCreateIn, operator: AdminUser, db: DbSession) -> dict:
    """新建账号。

    可同时把某个地块划给新用户（农户）。若地块已有归属，会在响应里
    返回 transferred_from，提示从谁那里转出，避免静默抢地。
    """
    return ok(user_service.create_user(db, payload, operator))


@router.patch("/{user_id}")
def update_user(
    user_id: int, payload: UserUpdateIn, operator: AdminUser, db: DbSession
) -> dict:
    return ok(user_service.update_user(db, user_id, payload, operator))


@router.post("/{user_id}/reset-password")
def reset_password(
    user_id: int, payload: PasswordResetIn, operator: AdminUser, db: DbSession
) -> dict:
    user_service.reset_password(db, user_id, payload.new_password, operator)
    return ok({"user_id": user_id, "reset": True})


@router.post("/{user_id}/plots/{plot_id}")
def assign_plot(user_id: int, plot_id: int, operator: AdminUser, db: DbSession) -> dict:
    return ok(user_service.set_plot_owner(db, plot_id, user_id, operator))


@router.delete("/{user_id}/plots/{plot_id}")
def unassign_plot(user_id: int, plot_id: int, operator: AdminUser, db: DbSession) -> dict:
    from app.core.errors import raise_param
    from app.models.farm import Plot

    plot = db.get(Plot, plot_id)
    if plot is not None and plot.owner_user_id != user_id:
        raise_param("该地块当前不归属此用户")
    return ok(user_service.set_plot_owner(db, plot_id, None, operator))
