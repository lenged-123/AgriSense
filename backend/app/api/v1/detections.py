"""识别结果查询与人工复核。"""
from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession, ensure_plot_access
from app.core.errors import ok, raise_not_found
from app.core.timeutil import now_iso
from app.models.detection import DetectionResult
from app.models.farm import Plot
from app.models.reading import MediaFile, SensorReading
from app.schemas.detection import DetectionReviewIn
from app.services import auth_service

router = APIRouter(prefix="/detections", tags=["detections"])


@router.get("")
def list_detections(
    user: CurrentUser,
    db: DbSession,
    plot_id: int | None = None,
    status: str | None = None,
    need_review: int | None = Query(None, ge=0, le=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    ids = auth_service.visible_plot_ids(db, user)
    if not ids:
        return ok({"items": [], "total": 0, "page": page, "page_size": page_size})

    query = (
        db.query(DetectionResult, MediaFile, SensorReading, Plot)
        .join(MediaFile, MediaFile.id == DetectionResult.media_id)
        .join(SensorReading, SensorReading.id == MediaFile.reading_id)
        .join(Plot, Plot.id == SensorReading.plot_id)
        .filter(SensorReading.plot_id.in_(ids))
    )
    if plot_id is not None:
        query = query.filter(SensorReading.plot_id == plot_id)
    if status:
        query = query.filter(DetectionResult.status == status)
    if need_review is not None:
        query = query.filter(DetectionResult.need_review == need_review)

    query = query.order_by(SensorReading.captured_at.desc())
    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()

    items = []
    for result, media, reading, plot in rows:
        items.append(
            {
                "media_id": result.media_id,
                "plot_id": plot.id,
                "plot_name": plot.name,
                "captured_at": reading.captured_at,
                "url": f"/api/v1/media/{media.id}/file",
                "thumb_url": f"/api/v1/media/{media.id}/file?thumb=1",
                "status": result.status,
                "model_version": result.model_version,
                "top_label": result.top_label,
                "top_label_cn": next(
                    (o.label_cn for o in result.objects if o.label == result.top_label),
                    None,
                ),
                "top_conf": result.top_conf,
                "need_review": bool(result.need_review),
                "object_count": len(result.objects),
                "reviewed_label": result.reviewed_label,
                "reviewed_at": result.reviewed_at,
            }
        )

    return ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.patch("/{media_id}")
def review_detection(
    media_id: int, payload: DetectionReviewIn, user: CurrentUser, db: DbSession
) -> dict:
    """人工复核识别结果。

    只写 reviewed_label，不动 top_label。复核记录包含人、时间、备注。
    """
    result = (
        db.query(DetectionResult)
        .filter(DetectionResult.media_id == media_id)
        .first()
    )
    if result is None:
        raise_not_found("识别结果不存在")

    media = db.get(MediaFile, media_id)
    if media is None:
        raise_not_found("图片不存在")
    reading = db.get(SensorReading, media.reading_id)
    plot = db.get(Plot, reading.plot_id) if reading else None
    if plot is None:
        raise_not_found("图片所属地块不存在")
    ensure_plot_access(user, plot)

    result.reviewed_label = payload.reviewed_label.strip()
    result.reviewed_by = user.id
    result.reviewed_at = now_iso()
    result.status = "reviewed"
    result.need_review = 0
    if payload.note:
        result.error_msg = payload.note[:200]
    db.commit()
    db.refresh(result)

    return ok(
        {
            "media_id": result.media_id,
            "status": result.status,
            "top_label": result.top_label,
            "reviewed_label": result.reviewed_label,
            "reviewed_at": result.reviewed_at,
        }
    )
