"""区域监控地图的领域逻辑（FR-039~FR-045）。

三条设计取舍：

1. **越界坐标丢弃位置、不失败上报**。设备 GPS 抖动、室内无星是常态，
   因为一个定位字段把整条遥测打回去，等于用天气原因丢数据。
   所以坐标校验只在「是否采纳位置」这一层，遥测入库与幂等完全不受影响。
2. **不做轨迹表**。位置只覆盖写最新值。SRS R-01/R-07 明确不采集位置轨迹，
   一旦落历史表，合规边界就被突破了。
3. **多边形几何运算自己写**。只用到「自相交判定 / 点在多边形内 / 重心」三件事，
   为此引入 shapely 不值得——交付包体积和依赖每多一个都是失败点。
"""
from __future__ import annotations

import json
import logging
from typing import Iterable, Sequence

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import raise_forbidden, raise_param
from app.core.timeutil import now_iso
from app.models.device import Device
from app.models.farm import Plot
from app.models.reading import SensorReading
from app.models.user import User

logger = logging.getLogger(__name__)

# 国内农区的合法经纬度范围。境外坐标不是「错误」而是「不予采纳」，
# 避免把跨境/坐标系混用的问题静默写进库（SRS 2.6 约束 12）。
LAT_MIN, LAT_MAX = 3.0, 54.0
LNG_MIN, LNG_MAX = 73.0, 136.0

Point = tuple[float, float]  # (lat, lng)


# --------------------------------------------------------------------------- #
# 坐标与几何
# --------------------------------------------------------------------------- #
def in_service_area(lat: float, lng: float) -> bool:
    return LAT_MIN <= lat <= LAT_MAX and LNG_MIN <= lng <= LNG_MAX


def parse_boundary(raw: str | None) -> list[list[float]]:
    """boundary_json → [[lat, lng], ...]。坏数据返回空列表，不让一张坏图拖垮整页。"""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("地块边界 JSON 损坏，按无边界处理")
        return []
    if not isinstance(data, list):
        return []
    points: list[list[float]] = []
    for item in data:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return []
        try:
            points.append([float(item[0]), float(item[1])])
        except (TypeError, ValueError):
            return []
    return points


def dump_boundary(points: Iterable[Point]) -> str:
    return json.dumps([[round(p[0], 7), round(p[1], 7)] for p in points], ensure_ascii=False)


def centroid(points: Sequence[Point]) -> Point:
    """顶点重心。地块不一定是规则多边形，取顶点算术平均足够定位视野。"""
    n = len(points)
    return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n)


def _seg_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    """线段 ab 与 cd 是否真正相交（共端点不算）。"""
    def cross(p: Point, q: Point, r: Point) -> float:
        return (q[1] - p[1]) * (r[0] - p[0]) - (q[0] - p[0]) * (r[1] - p[1])

    d1, d2 = cross(c, d, a), cross(c, d, b)
    d3, d4 = cross(a, b, c), cross(a, b, d)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def is_self_intersecting(points: Sequence[Point]) -> bool:
    """多边形是否自相交。相邻边共享端点，必须排除，否则永远判相交。"""
    n = len(points)
    if n < 4:
        return False
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i or (j + 1) % n == i or (i + 1) % n == j:
                continue
            c, d = points[j], points[(j + 1) % n]
            if _seg_cross(a, b, c, d):
                return True
    return False


def point_in_polygon(lat: float, lng: float, points: Sequence[Point]) -> bool:
    """射线法。点在边界上时结果不稳定，但这里只用于画「偏离」角标，不需要严格。"""
    inside = False
    n = len(points)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        yi, xi = points[i]
        yj, xj = points[j]
        if (yi > lat) != (yj > lat):
            if lng < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi:
                inside = not inside
        j = i
    return inside


# --------------------------------------------------------------------------- #
# 写入
# --------------------------------------------------------------------------- #
def _normalize_boundary(raw_points: Sequence[Sequence[float]]) -> list[Point]:
    """校验并规范化边界：数量、范围、首点重复、自相交。

    首点重复是最常见的客户端行为（画完顺手点回起点），
    直接剥掉比报错友好——但它会让「顶点数 3」变成实际 2 个，所以先去重再判数量。
    """
    points: list[Point] = [
        (float(p[0]), float(p[1])) for p in raw_points if len(p) >= 2  # type: ignore[index]
    ]
    if len(points) >= 2 and abs(points[0][0] - points[-1][0]) < 1e-9 and abs(
        points[0][1] - points[-1][1]
    ) < 1e-9:
        points = points[:-1]

    if len(points) < 3:
        raise_param("边界至少需要 3 个不重合的顶点")
    if len(points) > settings.map_max_boundary_points:
        raise_param(f"边界顶点不能超过 {settings.map_max_boundary_points} 个")

    for lat, lng in points:
        if not in_service_area(lat, lng):
            raise_param(
                f"坐标超出服务范围：纬度需在 {LAT_MIN}~{LAT_MAX}、经度需在 {LNG_MIN}~{LNG_MAX}"
            )

    if is_self_intersecting(points):
        raise_param("边界多边形自相交，请重画")
    return points


def save_boundary(
    db: Session,
    plot: Plot,
    raw_points: Sequence[Sequence[float]],
    center: Point | None = None,
) -> Plot:
    points = _normalize_boundary(raw_points)
    clat, clng = center if center else centroid(points)
    if center and not in_service_area(clat, clng):
        raise_param("中心点超出服务范围")

    plot.boundary_json = dump_boundary(points)
    plot.center_lat, plot.center_lng = round(clat, 7), round(clng, 7)
    plot.geo_type = "polygon"
    plot.geo_source = "manual"
    plot.geo_updated_at = now_iso()
    db.commit()
    db.refresh(plot)
    return plot


def apply_device_location(
    db: Session,
    device: Device,
    lat: float | None,
    lng: float | None,
    fix_at: str | None = None,
    accuracy: float | None = None,
) -> bool:
    """把上报里的位置写进设备（覆盖写）。返回是否采纳。

    不抛异常是有意的：位置非法不能影响遥测入库与告警判定（SRS FR-041 异常处理）。
    """
    if lat is None or lng is None:
        return False
    if not in_service_area(lat, lng):
        logger.info("设备 %s 位置越界 %s,%s，丢弃本次位置", device.device_id, lat, lng)
        return False
    if accuracy is not None and accuracy > settings.map_loc_accuracy_max_m:
        logger.info(
            "设备 %s 定位精度 %.0fm 低于阈值，保留上次位置",
            device.device_id,
            accuracy,
        )
        return False

    device.last_lat = round(lat, 7)
    device.last_lng = round(lng, 7)
    device.last_fix_at = fix_at or now_iso()
    device.loc_source = "gps"
    device.loc_accuracy = accuracy
    return True


def set_manual_location(
    db: Session, device: Device, lat: float, lng: float, accuracy: float | None
) -> Device:
    """管理员手工修正位置。与 GPS 走同一张表、同一组字段，只改来源标记。"""
    if not in_service_area(lat, lng):
        raise_param(
            f"坐标超出服务范围：纬度需在 {LAT_MIN}~{LAT_MAX}、经度需在 {LNG_MIN}~{LNG_MAX}"
        )
    device.last_lat = round(lat, 7)
    device.last_lng = round(lng, 7)
    device.last_fix_at = now_iso()
    device.loc_source = "manual"
    device.loc_accuracy = accuracy
    db.commit()
    db.refresh(device)
    return device


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
def _pending_alert_by_device(db: Session, device_ids: Sequence[int]) -> dict[int, int]:
    """按设备统计待处理告警。

    alert_event 只记 plot_id 不记 device_id（告警是地块级的），
    所以经由 reading_id 回连到设备。设备没上报过图像时该告警不计入任何设备，
    这符合预期——那是地块级告警，不是某台设备的问题。
    """
    from app.models.alert import AlertEvent

    if not device_ids:
        return {}
    rows = (
        db.query(SensorReading.device_id, func.count(AlertEvent.id))
        .join(AlertEvent, AlertEvent.reading_id == SensorReading.id)
        .filter(AlertEvent.status == "pending", SensorReading.device_id.in_(device_ids))
        .group_by(SensorReading.device_id)
        .all()
    )
    return {device_id: count for device_id, count in rows}


def _plot_out(plot: Plot) -> dict:
    boundary = parse_boundary(plot.boundary_json)
    if plot.center_lat is not None and plot.center_lng is not None:
        center: dict | None = {"lat": plot.center_lat, "lng": plot.center_lng}
    elif boundary:
        clat, clng = centroid(boundary)  # 老数据只存了边界没存中心点时兜底
        center = {"lat": round(clat, 7), "lng": round(clng, 7)}
    else:
        center = None
    return {
        "id": plot.id,
        "code": plot.code,
        "name": plot.name,
        "area_m2": plot.area_m2,
        "crop_name": plot.crop.name if plot.crop else None,
        "owner_name": plot.owner.display_name if plot.owner else None,
        "status": plot.status,
        "geo_type": plot.geo_type or ("polygon" if boundary else "point"),
        "center": center,
        "boundary": boundary,
        "geo_updated_at": plot.geo_updated_at,
    }


def _device_out(
    device: Device, pending: int, plot_centers: dict[int, Point]
) -> dict:
    """设备点位。三态：alert（红）> online（绿）> offline/disabled（灰）。"""
    lat, lng = device.last_lat, device.last_lng
    located = lat is not None and lng is not None

    # 没装 GPS 的设备落在地块中心，前端用半透明样式标"位置未知"（FR-042）
    if not located and device.plot_id is not None:
        center = plot_centers.get(device.plot_id)
        if center:
            lat, lng = center
    elif not located:
        lat = lng = None

    return {
        "id": device.id,
        "device_id": device.device_id,
        "plot_id": device.plot_id,
        "status": "alert" if pending > 0 else device.status,
        "raw_status": device.status,
        "pending_alerts": pending,
        "lat": lat,
        "lng": lng,
        "located": located,
        "loc_source": device.loc_source or "none",
        "loc_accuracy": device.loc_accuracy,
        "last_fix_at": device.last_fix_at,
        "last_seen_at": device.last_seen_at,
        "fw_version": device.fw_version,
    }


def overview(db: Session, user: User) -> dict:
    """地图页首屏聚合：可见地块边界 + 设备点位 + 在线地图配置。

    权限直接复用 auth_service.visible_plot_ids，与列表页同一口径，
    不在这里另写一套过滤条件——两套过滤迟早会不一致（SRS S-12）。
    """
    from app.services import auth_service

    plot_ids = auth_service.visible_plot_ids(db, user)
    if not plot_ids:
        return {
            "config": {
                "provider": settings.map_provider,
                "key": settings.map_key,
                "degrade_ms": settings.map_degrade_ms,
            },
            "plots": [],
            "devices": [],
            "bounds": None,
            "stats": {"plot_count": 0, "device_total": 0, "device_online": 0, "alert_devices": 0},
        }

    plots = db.query(Plot).filter(Plot.id.in_(plot_ids)).order_by(Plot.id).all()
    devices = db.query(Device).filter(Device.plot_id.in_(plot_ids)).order_by(Device.id).all()

    plot_centers: dict[int, Point] = {}
    for plot in plots:
        if plot.center_lat is not None and plot.center_lng is not None:
            plot_centers[plot.id] = (plot.center_lat, plot.center_lng)
            continue
        boundary = parse_boundary(plot.boundary_json)
        if boundary:
            plot_centers[plot.id] = centroid(boundary)

    pending_map = _pending_alert_by_device(db, [d.id for d in devices])

    # 设备坐标越界（在地块多边形之外）只打角标，不阻断——那通常是 GPS 漂移，
    # 不是"设备被偷了"，当成异常去告警会制造噪声。
    boundary_by_plot = {p.id: parse_boundary(p.boundary_json) for p in plots}
    device_items = []
    for device in devices:
        item = _device_out(device, pending_map.get(device.id, 0), plot_centers)
        polygon = boundary_by_plot.get(device.plot_id or 0) or []
        if item["located"] and len(polygon) >= 3:
            item["off_boundary"] = not point_in_polygon(
                item["lat"], item["lng"], polygon
            )
        else:
            item["off_boundary"] = False
        device_items.append(item)

    lats: list[float] = []
    lngs: list[float] = []
    for plot in plots:
        boundary = boundary_by_plot.get(plot.id) or []
        if boundary:
            lats.extend(p[0] for p in boundary)
            lngs.extend(p[1] for p in boundary)
        elif plot.id in plot_centers:
            lats.append(plot_centers[plot.id][0])
            lngs.append(plot_centers[plot.id][1])
    for item in device_items:
        if item["located"]:
            lats.append(item["lat"])
            lngs.append(item["lng"])

    bounds = (
        {
            "min_lat": round(min(lats), 7),
            "min_lng": round(min(lngs), 7),
            "max_lat": round(max(lats), 7),
            "max_lng": round(max(lngs), 7),
        }
        if lats and lngs
        else None
    )

    return {
        "config": {
            "provider": settings.map_provider,
            "key": settings.browser_map_key,
            "degrade_ms": settings.map_degrade_ms,
        },
        "plots": [_plot_out(p) for p in plots],
        "devices": device_items,
        "bounds": bounds,
        "stats": {
            "plot_count": len(plots),
            "device_total": len(devices),
            "device_online": sum(1 for d in devices if d.status == "online"),
            "alert_devices": sum(1 for d in device_items if d["status"] == "alert"),
        },
    }


def ensure_admin(user: User) -> None:
    """边界维护与位置修正只给管理员（SRS 2.4 权限矩阵）。"""
    if user.role != "admin":
        raise_forbidden("仅管理员可维护地块边界与设备位置")
