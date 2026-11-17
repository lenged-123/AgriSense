"""看板总览。"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.core.errors import ok
from app.services import auth_service, stats_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/overview")
def overview(user: CurrentUser, db: DbSession) -> dict:
    ids = auth_service.visible_plot_ids(db, user)
    return ok(stats_service.overview(db, ids))
