"""认证接口。"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.core.errors import ok
from app.schemas.auth import ChangePasswordIn, LoginIn
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def do_login(payload: LoginIn, db: DbSession) -> dict:
    return ok(auth_service.login(db, payload.username, payload.password))


@router.post("/change-password")
def change_password(payload: ChangePasswordIn, user: CurrentUser, db: DbSession) -> dict:
    """修改本人口令。需要提供原口令。"""
    auth_service.change_password(db, user, payload.old_password, payload.new_password)
    return ok({"changed": True})


@router.get("/me")
def me(user: CurrentUser, db: DbSession) -> dict:
    return ok(
        {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "role": user.role,
            "plot_ids": auth_service.visible_plot_ids(db, user),
            "last_login_at": user.last_login_at,
        }
    )
