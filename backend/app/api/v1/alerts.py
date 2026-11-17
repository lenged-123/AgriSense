"""告警接口。"""
from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.core.errors import ok
from app.models.alert import AlertEvent
from app.models.farm import Plot
from app.schemas.alert import AlertPatchIn
from app.services import alert_service, auth_service

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("")
def list_alerts(
    user: CurrentUser,
    db: DbSession,
    status: str | None = None,
    level: str | None = None,
    plot_id: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    ids = auth_service.visible_plot_ids(db, user)
    if not ids:
        return ok({"items": [], "total": 0, "page": page, "page_size": page_size})

    query = (
        db.query(AlertEvent, Plot)
        .join(Plot, Plot.id == AlertEvent.plot_id)
        .filter(AlertEvent.plot_id.in_(ids))
    )
    if status:
        query = query.filter(AlertEvent.status == status)
    if level:
        query = query.filter(AlertEvent.level == level)
    if plot_id is not None:
        query = query.filter(AlertEvent.plot_id == plot_id)

    # 待处理优先，其次按时间倒序
    query = query.order_by(AlertEvent.created_at.desc())
    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()

    items = [
        alert_service.serialize(event, plot.name) for event, plot in rows
    ]
    return ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.patch("/{alert_id}")
def patch_alert(
    alert_id: int, payload: AlertPatchIn, user: CurrentUser, db: DbSession
) -> dict:
    event = alert_service.patch(
        db, user, alert_id, payload.status, payload.handle_note
    )
    plot = db.get(Plot, event.plot_id)
    return ok(alert_service.serialize(event, plot.name if plot else None))
