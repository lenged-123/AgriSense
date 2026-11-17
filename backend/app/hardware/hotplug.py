"""热插拔处理：快照比对 → 事件生成 → 状态更新。

约定：设备上报的 slots 数组是**全量快照**（空槽用 status='empty' 显式给出）。
未在数组中出现过的槽位不做处理——保守策略，避免设备漏报导致误判为"被拔掉"。
"""
import logging

from sqlalchemy.orm import Session

from app.core.timeutil import now_iso
from app.hardware import registry
from app.models.device import Device
from app.models.hardware import DeviceSlot, ModuleType, SlotEvent
from app.schemas.hardware import SlotSnapshot

logger = logging.getLogger(__name__)


def _resolve_type(db: Session, type_code: str | None) -> ModuleType | None:
    if not type_code:
        return None
    return db.query(ModuleType).filter(ModuleType.type_code == type_code).first()


def sync_slots(
    db: Session, device: Device, snapshots: list[SlotSnapshot]
) -> tuple[list[SlotEvent], list[DeviceSlot]]:
    """把上报的槽位快照与库中状态对齐，返回 (新产生的事件, 当前槽位列表)。"""
    if not snapshots:
        return [], []

    existing = {
        slot.slot_no: slot
        for slot in db.query(DeviceSlot).filter(DeviceSlot.device_id == device.id).all()
    }
    stamp = now_iso()
    events: list[SlotEvent] = []
    current: list[DeviceSlot] = []

    for snap in snapshots:
        module_type = _resolve_type(db, snap.module_type)
        # 报了类型但表里没有 -> unknown，仍然记录，便于发现"该补驱动了"
        status = snap.status
        if snap.module_type and module_type is None:
            status = "unknown"
        if status == "ok" and module_type is None:
            status = "empty"

        type_id = module_type.id if module_type else None
        old = existing.get(snap.slot_no)

        if old is None:
            old = DeviceSlot(
                device_id=device.id,
                slot_no=snap.slot_no,
                status="empty",
                updated_at=stamp,
            )
            db.add(old)
            db.flush()

        old_type_id = old.module_type_id
        old_sn = old.module_sn

        # 判定事件类型。error 优先于 inserted：
        # "插进来一个坏模块"比"插了一个模块"更需要被立刻看见。
        event_type: str | None = None
        module_changed = old_type_id != type_id or old_sn != snap.module_sn

        if status == "error" and module_changed:
            event_type = "error"
        elif status == "empty":
            if old_type_id is not None or old_sn:
                event_type = "removed"
        elif old_type_id is None and old_sn is None:
            event_type = "inserted"
        elif module_changed:
            event_type = "changed"

        if event_type:
            event = SlotEvent(
                device_id=device.id,
                slot_no=snap.slot_no,
                event_type=event_type,
                module_type_id=type_id,
                module_sn=snap.module_sn,
                type_code=snap.module_type,
                detail=snap.note,
                created_at=stamp,
            )
            db.add(event)
            events.append(event)
            logger.info(
                "插拔事件 device=%s slot=%s type=%s module=%s",
                device.device_id,
                snap.slot_no,
                event_type,
                snap.module_type,
            )

        old.module_type_id = type_id
        old.module_sn = snap.module_sn
        old.status = status
        old.note = snap.note
        old.last_seen_at = stamp
        old.updated_at = stamp
        if event_type in ("inserted", "changed") or old.installed_at is None:
            old.installed_at = stamp
        if status == "empty":
            old.installed_at = None

        current.append(old)

    db.flush()
    return events, current


def collect_metrics(
    snapshots: list[SlotSnapshot],
) -> tuple[dict[str, float], dict[str, dict[str, float]], int, list[str]]:
    """按驱动解析各槽位读数。

    返回 (四个固定指标, 扩展指标, is_valid, 告警原因列表)。
    固定指标进 sensor_reading 的列，其余进 extra JSON —— 这样新增传感器不用改表。
    """
    fixed: dict[str, float] = {}
    extra: dict[str, dict[str, float]] = {}
    is_valid = 1
    problems: list[str] = []

    for snap in snapshots:
        if snap.status not in ("ok", "unknown"):
            continue
        driver = registry.get(snap.module_type)
        parsed = driver.parse(snap.metrics or {})
        if not parsed:
            continue
        ok, reason = driver.validate(parsed)
        if not ok:
            is_valid = 0
            problems.append(f"slot{snap.slot_no} {reason}")
        for key, value in parsed.items():
            if key in ("temp", "humidity", "soil_moisture", "light") and key not in fixed:
                fixed[key] = value
            else:
                extra.setdefault(str(snap.slot_no), {})[key] = value

    return fixed, extra, is_valid, problems
