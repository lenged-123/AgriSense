"""统计与聚合查询。"""
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.timeutil import now, now_iso, parse_iso, to_iso
from app.models.detection import DetectionResult
from app.models.device import Device
from app.models.farm import Plot
from app.models.reading import MediaFile, SensorReading

MAX_RAW_POINTS = 5000
MAX_SPAN_DAYS = 31

METRIC_FIELDS = {
    "temp": SensorReading.temp,
    "humidity": SensorReading.humidity,
    "soil_moisture": SensorReading.soil_moisture,
    "light": SensorReading.light,
}


def _bucket_expr(granularity: str):
    """ISO8601 字符串按前缀切片即可分组：'2026-11-06T19:20:00+08:00'。

    hour -> 取前 13 位 '2026-11-06T19'
    day  -> 取前 10 位 '2026-11-06'
    """
    if granularity == "day":
        return func.substr(SensorReading.captured_at, 1, 10)
    return func.substr(SensorReading.captured_at, 1, 13)


def timeseries(
    db: Session,
    plot_id: int,
    start: str,
    end: str,
    metrics: list[str] | None = None,
    granularity: str = "hour",
) -> dict:
    metrics = metrics or list(METRIC_FIELDS)
    metrics = [m for m in metrics if m in METRIC_FIELDS]
    if not metrics:
        metrics = list(METRIC_FIELDS)

    start_dt, end_dt = parse_iso(start), parse_iso(end)
    downsampled = False

    # 跨度超过 31 天强制按天聚合，避免返回海量点
    if (end_dt - start_dt) > timedelta(days=MAX_SPAN_DAYS) and granularity != "day":
        granularity = "day"
        downsampled = True

    if granularity not in ("raw", "hour", "day"):
        granularity = "hour"

    base_filter = (
        SensorReading.plot_id == plot_id,
        SensorReading.captured_at >= to_iso(start_dt),
        SensorReading.captured_at <= to_iso(end_dt),
    )

    if granularity == "raw":
        rows = (
            db.query(SensorReading)
            .filter(*base_filter)
            .order_by(SensorReading.captured_at)
            .limit(MAX_RAW_POINTS + 1)
            .all()
        )
        if len(rows) > MAX_RAW_POINTS:
            rows = rows[:MAX_RAW_POINTS]
            downsampled = True
        points = [
            {
                "ts": r.captured_at,
                **{m: getattr(r, m) for m in metrics},
            }
            for r in rows
        ]
        return {
            "granularity": "raw",
            "downsampled": downsampled,
            "points": points,
        }

    bucket = _bucket_expr(granularity).label("bucket")
    columns = [bucket] + [
        func.avg(METRIC_FIELDS[m]).label(m) for m in metrics
    ]
    rows = (
        db.query(*columns)
        .filter(*base_filter)
        .group_by(bucket)
        .order_by(bucket)
        .all()
    )

    points = []
    for row in rows:
        item = {"ts": row[0]}
        for idx, metric in enumerate(metrics, start=1):
            value = row[idx]
            item[metric] = round(float(value), 1) if value is not None else None
        points.append(item)

    return {"granularity": granularity, "downsampled": downsampled, "points": points}


def latest_reading(db: Session, plot_id: int) -> SensorReading | None:
    return (
        db.query(SensorReading)
        .filter(SensorReading.plot_id == plot_id)
        .order_by(SensorReading.captured_at.desc(), SensorReading.id.desc())
        .first()
    )


def latest_detection(db: Session, plot_id: int):
    """该地块最近一条带图的识别结果。"""
    return (
        db.query(DetectionResult)
        .join(MediaFile, MediaFile.id == DetectionResult.media_id)
        .join(SensorReading, SensorReading.id == MediaFile.reading_id)
        .filter(SensorReading.plot_id == plot_id)
        .order_by(SensorReading.captured_at.desc(), DetectionResult.id.desc())
        .first()
    )


def overview(db: Session, plot_ids: list[int]) -> dict:
    """看板总览。plot_ids 为当前用户可见范围。"""
    from app.models.alert import AlertEvent

    plots = (
        db.query(Plot).filter(Plot.id.in_(plot_ids)).order_by(Plot.id).all()
        if plot_ids
        else []
    )

    today_prefix = to_iso(now())[:10]

    device_total = (
        db.query(func.count(Device.id)).filter(Device.plot_id.in_(plot_ids)).scalar()
        if plot_ids
        else 0
    )
    device_online = (
        db.query(func.count(Device.id))
        .filter(Device.plot_id.in_(plot_ids), Device.status == "online")
        .scalar()
        if plot_ids
        else 0
    )
    pending_alerts = (
        db.query(func.count(AlertEvent.id))
        .filter(AlertEvent.plot_id.in_(plot_ids), AlertEvent.status == "pending")
        .scalar()
        if plot_ids
        else 0
    )
    today_readings = (
        db.query(func.count(SensorReading.id))
        .filter(
            SensorReading.plot_id.in_(plot_ids),
            SensorReading.captured_at >= today_prefix,
        )
        .scalar()
        if plot_ids
        else 0
    )
    today_detections = (
        db.query(func.count(DetectionResult.id))
        .join(MediaFile, MediaFile.id == DetectionResult.media_id)
        .join(SensorReading, SensorReading.id == MediaFile.reading_id)
        .filter(
            SensorReading.plot_id.in_(plot_ids),
            SensorReading.captured_at >= today_prefix,
        )
        .scalar()
        if plot_ids
        else 0
    )

    cards = []
    for plot in plots:
        reading = latest_reading(db, plot.id)
        device = db.query(Device).filter(Device.plot_id == plot.id).first()
        thumb = (
            db.query(MediaFile)
            .join(SensorReading, SensorReading.id == MediaFile.reading_id)
            .filter(SensorReading.plot_id == plot.id)
            .order_by(SensorReading.captured_at.desc())
            .first()
        )
        plot_pending = (
            db.query(func.count(AlertEvent.id))
            .filter(AlertEvent.plot_id == plot.id, AlertEvent.status == "pending")
            .scalar()
        )
        cards.append(
            {
                "id": plot.id,
                "code": plot.code,
                "name": plot.name,
                "crop_name": plot.crop.name if plot.crop else None,
                "latest_temp": reading.temp if reading else None,
                "latest_humidity": reading.humidity if reading else None,
                "latest_soil": reading.soil_moisture if reading else None,
                "latest_light": reading.light if reading else None,
                "latest_captured_at": reading.captured_at if reading else None,
                "latest_thumb_url": f"/api/v1/media/{thumb.id}/file?thumb=1" if thumb else None,
                "pending_alert_count": plot_pending,
                "device_online": bool(device and device.status == "online"),
            }
        )

    recent = (
        db.query(AlertEvent)
        .filter(AlertEvent.plot_id.in_(plot_ids))
        .order_by(AlertEvent.created_at.desc())
        .limit(5)
        .all()
        if plot_ids
        else []
    )
    plot_name_map = {p.id: p.name for p in plots}

    return {
        "stat": {
            "plot_count": len(plots),
            "device_online": device_online,
            "device_total": device_total,
            "pending_alerts": pending_alerts,
            "today_readings": today_readings,
            "today_detections": today_detections,
        },
        "plots": cards,
        "recent_alerts": [
            {
                "id": a.id,
                "plot_name": plot_name_map.get(a.plot_id),
                "metric": a.metric,
                "level": a.level,
                "message": a.message,
                "status": a.status,
                "created_at": a.created_at,
            }
            for a in recent
        ],
        "server_time": now_iso(),
    }
