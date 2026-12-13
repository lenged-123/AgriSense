"""地块查询：列表、详情聚合、时序、图片墙、区域边界维护。"""
import json

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession, ensure_plot_access
from app.core.errors import ok, raise_not_found, raise_param
from app.core.timeutil import iso_valid, now_iso
from app.models.audit import AuditLog
from app.models.detection import DetectionResult
from app.models.farm import Plot
from app.models.reading import MediaFile, SensorReading
from app.schemas.map import BoundaryIn
from app.services import auth_service, map_service, stats_service

router = APIRouter(prefix="/plots", tags=["plots"])


def _plot_brief(plot: Plot) -> dict:
    return {
        "id": plot.id,
        "code": plot.code,
        "name": plot.name,
        "area_m2": plot.area_m2,
        "crop": (
            {
                "id": plot.crop.id,
                "name": plot.crop.name,
                "variety": plot.crop.variety,
                "growth_stage": plot.crop.growth_stage,
            }
            if plot.crop
            else None
        ),
        "owner": (
            {"id": plot.owner.id, "display_name": plot.owner.display_name}
            if plot.owner
            else None
        ),
        "location_desc": plot.location_desc,
        "status": plot.status,
    }


def _detection_brief(result: DetectionResult | None) -> dict | None:
    if result is None:
        return None
    return {
        "media_id": result.media_id,
        "status": result.status,
        "top_label": result.top_label,
        "top_label_cn": next(
            (o.label_cn for o in result.objects if o.label == result.top_label), None
        ),
        "top_conf": result.top_conf,
        "need_review": bool(result.need_review),
        "model_version": result.model_version,
        "objects": [
            {
                "label": o.label,
                "label_cn": o.label_cn,
                "confidence": o.confidence,
                "bbox": {"x": o.bbox_x, "y": o.bbox_y, "w": o.bbox_w, "h": o.bbox_h},
            }
            for o in result.objects
        ],
    }


@router.get("")
def list_plots(
    user: CurrentUser,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    ids = auth_service.visible_plot_ids(db, user)
    if not ids:
        return ok({"items": [], "total": 0, "page": page, "page_size": page_size})

    query = db.query(Plot).filter(Plot.id.in_(ids)).order_by(Plot.id)
    total = query.count()
    plots = query.offset((page - 1) * page_size).limit(page_size).all()

    from app.models.alert import AlertEvent
    from app.models.device import Device
    from sqlalchemy import func

    items = []
    for plot in plots:
        reading = stats_service.latest_reading(db, plot.id)
        item = _plot_brief(plot)
        item.update(
            {
                "device_count": db.query(func.count(Device.id))
                .filter(Device.plot_id == plot.id)
                .scalar(),
                "online_device_count": db.query(func.count(Device.id))
                .filter(Device.plot_id == plot.id, Device.status == "online")
                .scalar(),
                "pending_alert_count": db.query(func.count(AlertEvent.id))
                .filter(AlertEvent.plot_id == plot.id, AlertEvent.status == "pending")
                .scalar(),
                "latest_reading_at": reading.captured_at if reading else None,
            }
        )
        items.append(item)

    return ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.get("/{plot_id}")
def get_plot(plot_id: int, user: CurrentUser, db: DbSession) -> dict:
    """详情页首屏聚合：一个请求返回页面所需全部数据。"""
    plot = db.get(Plot, plot_id)
    if plot is None:
        raise_not_found("地块不存在")
    ensure_plot_access(user, plot)

    from app.models.alert import AlertEvent
    from app.models.device import Device
    from sqlalchemy import func

    reading = stats_service.latest_reading(db, plot.id)
    detection = stats_service.latest_detection(db, plot.id)
    devices = db.query(Device).filter(Device.plot_id == plot.id).all()

    pending = (
        db.query(func.count(AlertEvent.id))
        .filter(AlertEvent.plot_id == plot.id, AlertEvent.status == "pending")
        .scalar()
    )
    today = (
        db.query(func.count(AlertEvent.id))
        .filter(
            AlertEvent.plot_id == plot.id,
            AlertEvent.created_at >= f"{now_iso()[:10]}",
        )
        .scalar()
    )

    return ok(
        {
            "plot": _plot_brief(plot),
            "devices": [
                {
                    "id": d.id,
                    "device_id": d.device_id,
                    "status": d.status,
                    "last_seen_at": d.last_seen_at,
                    "fw_version": d.fw_version,
                }
                for d in devices
            ],
            "latest_reading": (
                {
                    "id": reading.id,
                    "captured_at": reading.captured_at,
                    "temp": reading.temp,
                    "humidity": reading.humidity,
                    "soil_moisture": reading.soil_moisture,
                    "light": reading.light,
                    "is_valid": bool(reading.is_valid),
                }
                if reading
                else None
            ),
            "latest_detection": _detection_brief(detection),
            "alert_summary": {"pending": pending, "today": today},
        }
    )


@router.get("/{plot_id}/timeseries")
def get_timeseries(
    plot_id: int,
    user: CurrentUser,
    db: DbSession,
    start: str = Query(alias="from"),
    end: str = Query(alias="to"),
    metrics: str | None = None,
    granularity: str = "hour",
) -> dict:
    plot = db.get(Plot, plot_id)
    if plot is None:
        raise_not_found("地块不存在")
    ensure_plot_access(user, plot)

    if not iso_valid(start) or not iso_valid(end):
        raise_param("from / to 必须是 ISO8601 时间")

    metric_list = [m.strip() for m in metrics.split(",")] if metrics else None
    return ok(
        stats_service.timeseries(db, plot_id, start, end, metric_list, granularity)
    )


@router.get("/{plot_id}/media")
def list_media(
    plot_id: int,
    user: CurrentUser,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100),
) -> dict:
    plot = db.get(Plot, plot_id)
    if plot is None:
        raise_not_found("地块不存在")
    ensure_plot_access(user, plot)

    query = (
        db.query(MediaFile, SensorReading, DetectionResult)
        .join(SensorReading, SensorReading.id == MediaFile.reading_id)
        .outerjoin(DetectionResult, DetectionResult.media_id == MediaFile.id)
        .filter(SensorReading.plot_id == plot_id)
        .order_by(SensorReading.captured_at.desc())
    )
    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()

    items = []
    for media, reading, detection in rows:
        items.append(
            {
                "media_id": media.id,
                "reading_id": reading.id,
                "captured_at": reading.captured_at,
                "url": f"/api/v1/media/{media.id}/file",
                "thumb_url": f"/api/v1/media/{media.id}/file?thumb=1",
                "width": media.width,
                "height": media.height,
                "detection": (
                    {
                        "status": detection.status,
                        "top_label": detection.top_label,
                        "top_label_cn": next(
                            (
                                o.label_cn
                                for o in detection.objects
                                if o.label == detection.top_label
                            ),
                            None,
                        ),
                        "top_conf": detection.top_conf,
                        "need_review": bool(detection.need_review),
                        "object_count": len(detection.objects),
                    }
                    if detection
                    else None
                ),
            }
        )

    return ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.put("/{plot_id}/boundary")
def put_boundary(
    plot_id: int, payload: BoundaryIn, user: CurrentUser, db: DbSession
) -> dict:
    """保存地块中心点与多边形边界（FR-040）。

    权限顺序：先判地块归属（越权不泄露存在性），再判管理员身份。
    反过来的话农户会先拿到"仅管理员可操作"，等于确认了地块存在。
    """
    plot = db.get(Plot, plot_id)
    if plot is None:
        raise_not_found("地块不存在")
    ensure_plot_access(user, plot)
    map_service.ensure_admin(user)

    center = (payload.center.lat, payload.center.lng) if payload.center else None
    points = [[p.lat, p.lng] for p in payload.boundary]
    map_service.save_boundary(db, plot, points, center)
    vertex_count = len(map_service.parse_boundary(plot.boundary_json))

    db.add(
        AuditLog(
            user_id=user.id,
            action="plot.boundary.update",
            target=f"plot:{plot.id}",
            detail=json.dumps(
                {"plot_code": plot.code, "vertex_count": vertex_count}, ensure_ascii=False
            ),
            result="ok",
            created_at=now_iso(),
        )
    )
    db.commit()

    return ok(
        {
            "plot_id": plot.id,
            "geo_type": plot.geo_type,
            "center": {"lat": plot.center_lat, "lng": plot.center_lng},
            "vertex_count": vertex_count,
            "geo_updated_at": plot.geo_updated_at,
        }
    )
