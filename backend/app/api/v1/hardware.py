"""硬件模块化接口：设备、槽位、插拔事件、模块类型注册表、设备位置修正。"""
import json

from fastapi import APIRouter, Query
from sqlalchemy import func

from app.api.deps import CurrentUser, DbSession, ensure_plot_access
from app.core.config import settings
from app.core.errors import ok, raise_not_found
from app.core.timeutil import now, now_iso, parse_iso
from app.hardware import registry
from app.models.alert import AlertEvent
from app.models.audit import AuditLog
from app.models.device import Device
from app.models.farm import Plot
from app.models.hardware import DeviceSlot, SlotEvent
from app.schemas.map import DeviceLocationIn
from app.schemas.location import DeviceLocation
from app.services import auth_service, map_service

router = APIRouter(tags=["hardware"])

EVENT_CN = {
    "inserted": "插入",
    "removed": "拔出",
    "changed": "更换",
    "error": "故障",
}
STATUS_CN = {
    "ok": "正常",
    "empty": "空槽",
    "error": "故障",
    "unknown": "未识别",
}


def _slot_out(slot: DeviceSlot) -> dict:
    type_code = slot.module_type.type_code if slot.module_type else None
    driver = registry.get(type_code) if type_code else None
    return {
        "slot_no": slot.slot_no,
        "status": slot.status,
        "status_cn": STATUS_CN.get(slot.status, slot.status),
        "module_type": type_code,
        "module_name": slot.module_type.name if slot.module_type else None,
        "module_sn": slot.module_sn,
        "driver_key": driver.driver_key if driver else None,
        "driver_known": registry.is_known(type_code),
        "protocol": driver.protocol if driver else None,
        "installed_at": slot.installed_at,
        "last_seen_at": slot.last_seen_at,
        "note": slot.note,
    }


def _visible_device_ids(db, user) -> list[int]:
    plot_ids = auth_service.visible_plot_ids(db, user)
    if not plot_ids:
        return []
    return [
        row[0]
        for row in db.query(Device.id).filter(Device.plot_id.in_(plot_ids)).all()
    ]


@router.get("/devices")
def list_devices(user: CurrentUser, db: DbSession) -> dict:
    """设备列表。含槽位数量与在线状态，供"设备与模块"页使用。"""
    device_ids = _visible_device_ids(db, user)
    if not device_ids:
        return ok({"items": [], "total": 0})

    devices = db.query(Device).filter(Device.id.in_(device_ids)).order_by(Device.id).all()
    plot_map = {
        p.id: p for p in db.query(Plot).filter(Plot.id.in_([d.plot_id for d in devices])).all()
    }

    items = []
    for dev in devices:
        slots = (
            db.query(DeviceSlot)
            .filter(DeviceSlot.device_id == dev.id)
            .order_by(DeviceSlot.slot_no)
            .all()
        )
        occupied = [s for s in slots if s.status in ("ok", "error", "unknown")]
        items.append(
            {
                "id": dev.id,
                "device_id": dev.device_id,
                "plot_id": dev.plot_id,
                "plot_name": plot_map[dev.plot_id].name if dev.plot_id in plot_map else None,
                "location": dev.location,
                "status": dev.status,
                "fw_version": dev.fw_version,
                "interval_s": dev.interval_s,
                "last_seen_at": dev.last_seen_at,
                "slot_count": len(slots),
                "module_count": len(occupied),
                "unknown_module_count": sum(1 for s in occupied if s.status == "unknown"),
                "health": _health_out(db, dev),
            }
        )
    return ok({"items": items, "total": len(items)})


def _device_or_404(db, user, device_id: str) -> Device:
    dev = db.query(Device).filter(Device.device_id == device_id).first()
    if dev is None:
        raise_not_found("设备不存在")
    plot = db.get(Plot, dev.plot_id) if dev.plot_id else None
    if plot is not None:
        ensure_plot_access(user, plot)
    return dev


@router.get("/map-config")
def map_config(user: CurrentUser) -> dict:
    return ok({"key": settings.browser_map_key})


@router.put("/devices/{device_id}/location")
def update_monitoring_area(
    device_id: str, location: DeviceLocation, user: CurrentUser, db: DbSession,
) -> dict:
    """保存地块内设备的监测配置，不改动区域地图的定位和地块边界。"""
    dev = _device_or_404(db, user, device_id)
    if not dev.plot_id or db.get(Plot, dev.plot_id) is None:
        raise_not_found("设备尚未绑定地块")
    dev.location = location.model_dump(exclude_none=True)
    db.commit()
    return ok({"location": dev.location})


def _health_out(db, dev) -> dict:
    """把"设备 + 健康快照"折算成前端能直接用的连接状态。

    在线判定放在服务端：阈值由上报周期推出（interval_s × 2.5，下限 60s），
    周期从 60s 调到 300s 时不会误判成离线。
    """
    from app.models.health import DeviceHealth

    health = db.query(DeviceHealth).filter(DeviceHealth.device_id == dev.id).first()
    interval = dev.interval_s or 60
    threshold = max(60, int(interval * 2.5))

    seconds = None
    if dev.last_seen_at:
        try:
            seconds = int((now() - parse_iso(dev.last_seen_at)).total_seconds())
        except (ValueError, TypeError):
            seconds = None

    if dev.status == "disabled":
        state = "disabled"
    elif seconds is not None and seconds <= threshold:
        state = "online"
    else:
        state = "offline"

    return {
        "device_id": dev.device_id,
        "state": state,
        "state_cn": {"online": "在线", "offline": "离线", "disabled": "已停用"}[state],
        "connected": state == "online",
        "last_seen_at": dev.last_seen_at,
        "seconds_since_seen": seconds,
        "offline_threshold_s": threshold,
        "interval_s": dev.interval_s,
        "fw_version": dev.fw_version,
        "system": (
            {
                "cpu_temp": health.cpu_temp,
                "cpu_load_1m": health.cpu_load_1m,
                "mem_used_pct": health.mem_used_pct,
                "disk_used_pct": health.disk_used_pct,
                "uptime_s": health.uptime_s,
                "board_model": health.board_model,
                "os_version": health.os_version,
                "reported_at": health.reported_at,
            }
            if health
            else None
        ),
    }


@router.get("/devices/{device_id}/health")
def get_health(device_id: str, user: CurrentUser, db: DbSession) -> dict:
    """开发板当前状态：连接状态 + 运行指标 + 离线阈值。"""
    dev = _device_or_404(db, user, device_id)
    return ok(_health_out(db, dev))


@router.get("/devices/{device_id}/slots")
def list_slots(device_id: str, user: CurrentUser, db: DbSession) -> dict:
    """设备当前槽位状态。前端据此渲染"插槽面板"。"""
    dev = _device_or_404(db, user, device_id)
    slots = (
        db.query(DeviceSlot)
        .filter(DeviceSlot.device_id == dev.id)
        .order_by(DeviceSlot.slot_no)
        .all()
    )
    return ok(
        {
            "device_id": dev.device_id,
            "status": dev.status,
            "last_seen_at": dev.last_seen_at,
            "slots": [_slot_out(s) for s in slots],
            "occupied": sum(1 for s in slots if s.status != "empty"),
            "total": len(slots),
        }
    )


@router.get("/devices/{device_id}/slot-events")
def list_device_events(
    device_id: str,
    user: CurrentUser,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    dev = _device_or_404(db, user, device_id)
    query = (
        db.query(SlotEvent)
        .filter(SlotEvent.device_id == dev.id)
        .order_by(SlotEvent.created_at.desc(), SlotEvent.id.desc())
    )
    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    return ok(
        {
            "items": [_event_out(e, dev.device_id) for e in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


def _event_out(event: SlotEvent, device_code: str | None) -> dict:
    return {
        "id": event.id,
        "device_id": device_code,
        "slot_no": event.slot_no,
        "event_type": event.event_type,
        "event_cn": EVENT_CN.get(event.event_type, event.event_type),
        "module_type": event.type_code,
        "module_sn": event.module_sn,
        "detail": event.detail,
        "created_at": event.created_at,
    }


@router.get("/slot-events")
def list_all_events(
    user: CurrentUser,
    db: DbSession,
    event_type: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> dict:
    """全局插拔事件流水，用于运维排查"什么时候插了什么"。"""
    device_ids = _visible_device_ids(db, user)
    if not device_ids:
        return ok({"items": [], "total": 0, "page": page, "page_size": page_size})

    query = db.query(SlotEvent).filter(SlotEvent.device_id.in_(device_ids))
    if event_type:
        query = query.filter(SlotEvent.event_type == event_type)
    query = query.order_by(SlotEvent.created_at.desc(), SlotEvent.id.desc())

    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    code_map = {
        d.id: d.device_id for d in db.query(Device).filter(Device.id.in_(device_ids)).all()
    }
    return ok(
        {
            "items": [_event_out(e, code_map.get(e.device_id)) for e in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/module-types")
def list_module_types() -> dict:
    """模块类型注册表。

    直接来自驱动注册表而非数据库 —— 代码里没有驱动，库里登记了也用不了。
    前端据此知道"系统支持哪些模块、每个模块能测什么"。
    """
    return ok({"items": registry.snapshot_schema(), "total": len(registry.all_types())})


@router.patch("/devices/{device_id}/location")
def patch_device_location(
    device_id: str, payload: DeviceLocationIn, user: CurrentUser, db: DbSession
) -> dict:
    """管理员手工修正设备位置（FR-041 的 manual 来源）。

    与 GPS 写同一组字段，只改 loc_source。存在的意义：室内、棚下、
    或 GPS 模块损坏时，地图上不能没有这台设备。
    """
    dev = _device_or_404(db, user, device_id)
    map_service.ensure_admin(user)

    map_service.set_manual_location(
        db, dev, payload.lat, payload.lng, payload.accuracy
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="device.location.update",
            target=f"device:{dev.device_id}",
            detail=json.dumps(
                {"lat": dev.last_lat, "lng": dev.last_lng}, ensure_ascii=False
            ),
            result="ok",
            created_at=now_iso(),
        )
    )
    db.commit()

    return ok(
        {
            "device_id": dev.device_id,
            "lat": dev.last_lat,
            "lng": dev.last_lng,
            "loc_source": dev.loc_source,
            "loc_accuracy": dev.loc_accuracy,
            "last_fix_at": dev.last_fix_at,
        }
    )
