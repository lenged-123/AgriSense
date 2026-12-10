"""上报链路：校验、幂等、落盘、入库。

三条设计要点（对应 SRS / SAD）：
1. 先落库后识别 —— 接口在数据入库后立即返回，识别是异步的；
2. 幂等靠数据库唯一约束，不靠应用层"先查后插"（并发下会漏）；
3. 越界数据标记 is_valid=0 入库而非丢弃，便于发现传感器故障。
"""
import hashlib
import io
import json
import logging
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode, raise_param
from app.core.timeutil import now_iso, parse_iso
from app.hardware import hotplug
from app.models.detection import DetectionResult
from app.models.device import Device
from app.models.health import DeviceHealth
from app.models.reading import MediaFile, SensorReading
from app.schemas.device import ReportMeta
from app.services import map_service

logger = logging.getLogger(__name__)

# 量程校验表：超出视为异常，但数据仍然入库并打标记
METRIC_RANGES: dict[str, tuple[float, float]] = {
    "temp": (-40.0, 80.0),
    "humidity": (0.0, 100.0),
    "soil_moisture": (0.0, 100.0),
    "light": (0.0, 200000.0),
}

_ALLOWED_FORMATS = {"JPEG": ".jpg", "PNG": ".png"}


def parse_meta(raw: str) -> ReportMeta:
    import json

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise_param(f"meta 不是合法 JSON: {exc}")
    if not isinstance(payload, dict):
        raise_param("meta 必须是 JSON 对象")
    try:
        return ReportMeta(**payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(p) for p in first.get("loc", []))
        raise_param(f"meta.{field}: {first.get('msg', '非法值')}")


def check_device_scope(device: Device, meta: ReportMeta) -> None:
    """设备只能为自己绑定的地块上报。

    没有这条校验，任一设备密钥泄露即可往任意地块灌数据。
    """
    if meta.device_id != device.device_id:
        raise AppError(ErrorCode.DEVICE_KEY_INVALID, "device_id 与密钥不匹配", 401)
    if device.plot_id is not None and meta.plot_id != device.plot_id:
        raise AppError(ErrorCode.FORBIDDEN, "该设备未绑定到目标地块", 403)


def normalize_telemetry(meta: ReportMeta) -> tuple[dict[str, float | None], int]:
    """返回 (字段字典, is_valid)。任一分量越界即整体标记无效。"""
    values: dict[str, float | None] = {k: None for k in METRIC_RANGES}
    if meta.telemetry is not None:
        for key in METRIC_RANGES:
            values[key] = getattr(meta.telemetry, key, None)

    is_valid = 1
    for key, value in values.items():
        if value is None:
            continue
        low, high = METRIC_RANGES[key]
        if not (low <= value <= high):
            logger.warning("遥测越界 %s=%s 超出 [%s, %s]", key, value, low, high)
            is_valid = 0
    return values, is_valid


def read_image(image: UploadFile | None) -> tuple[bytes, str] | tuple[None, None]:
    """读取并校验图片。返回 (原始字节, 扩展名)。"""
    if image is None:
        return None, None

    max_bytes = settings.media_max_bytes
    raw = image.file.read(max_bytes + 1)
    if not raw:
        raise_param("图片为空")
    if len(raw) > max_bytes:
        raise AppError(
            ErrorCode.TOO_LARGE,
            f"图片超过 {max_bytes // 1024} KB 限制",
            413,
        )

    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = (probe.format or "").upper()
        probe.verify()
    except (UnidentifiedImageError, OSError, ValueError):
        raise AppError(ErrorCode.UNSUPPORTED_TYPE, "文件不是有效的图片", 415)

    if fmt not in _ALLOWED_FORMATS:
        raise AppError(
            ErrorCode.UNSUPPORTED_TYPE, f"仅支持 JPEG / PNG，收到 {fmt or '未知'}", 415
        )

    # verify() 之后对象不可再用，重新打开取尺寸
    with Image.open(io.BytesIO(raw)) as img:
        width, height = img.size
    if width <= 0 or height <= 0:
        raise AppError(ErrorCode.UNSUPPORTED_TYPE, "图片尺寸非法", 415)

    return raw, _ALLOWED_FORMATS[fmt]


def save_image(device_id: str, captured_at: str, msg_id: str, raw: bytes, ext: str) -> str:
    """按 年/月/日/设备 分目录落盘，返回相对路径。"""
    dt = parse_iso(captured_at)
    safe_msg = "".join(c for c in msg_id if c.isalnum() or c in "-_")[:16] or "m"
    rel = Path(f"{dt:%Y/%m/%d}/{device_id}/{dt:%H%M%S}_{safe_msg}{ext}")
    target = settings.media_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return rel.as_posix()


def _existing(db: Session, device_pk: int, msg_id: str) -> SensorReading | None:
    return (
        db.query(SensorReading)
        .filter(
            SensorReading.device_id == device_pk,
            SensorReading.client_msg_id == msg_id,
        )
        .first()
    )


def _result_of(db: Session, reading: SensorReading) -> dict:
    media = db.query(MediaFile).filter(MediaFile.reading_id == reading.id).first()
    return {
        "record_id": reading.id,
        "media_id": media.id if media else None,
        "duplicated": True,
        "slot_events": [],
    }


def handle_report(db: Session, device: Device, meta_raw: str, image: UploadFile | None) -> dict:
    """处理一次上报。返回 dict，含 is_new 标记供路由决定状态码。"""
    meta = parse_meta(meta_raw)
    check_device_scope(device, meta)

    # 快速路径：已存在直接返回，避免重复读图与写盘
    existed = _existing(db, device.id, meta.client_msg_id)
    if existed is not None:
        return _result_of(db, existed)

    raw, ext = read_image(image)
    values, is_valid = normalize_telemetry(meta)

    # 模块化路径：按槽位快照解析读数，并把与上次的差异记为插拔事件。
    # 槽位里的指标优先于 telemetry —— 前者来自模块身份识别，更可信。
    extra_json: str | None = None
    slot_events: list[dict] = []
    if meta.slots:
        events, _slots = hotplug.sync_slots(db, device, meta.slots)
        slot_events = [
            {
                "slot_no": event.slot_no,
                "event_type": event.event_type,
                "type_code": event.type_code,
                "module_sn": event.module_sn,
            }
            for event in events
        ]
        fixed, extra_map, slot_valid, problems = hotplug.collect_metrics(meta.slots)
        values.update(fixed)
        if extra_map:
            extra_json = json.dumps(extra_map, ensure_ascii=False)
        if slot_valid == 0:
            is_valid = 0
            logger.warning("槽位读数越界: %s", "; ".join(problems))

    saved_path: Path | None = None
    rel_path: str | None = None
    width = height = None
    nbytes = digest = None

    if raw is not None and ext is not None:
        rel_path = save_image(device.device_id, meta.captured_at, meta.client_msg_id, raw, ext)
        saved_path = settings.media_path / rel_path
        nbytes = len(raw)
        digest = hashlib.sha256(raw).hexdigest()
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size

    try:
        reading = SensorReading(
            device_id=device.id,
            plot_id=meta.plot_id,
            client_msg_id=meta.client_msg_id,
            captured_at=meta.captured_at,
            server_received_at=now_iso(),
            temp=values["temp"],
            humidity=values["humidity"],
            soil_moisture=values["soil_moisture"],
            light=values["light"],
            extra=extra_json,
            is_valid=is_valid,
        )
        db.add(reading)
        db.flush()  # 唯一约束在此触发

        media_id = None
        if rel_path is not None:
            media = MediaFile(
                reading_id=reading.id,
                rel_path=rel_path,
                width=width,
                height=height,
                nbytes=nbytes,
                sha256=digest,
            )
            db.add(media)
            db.flush()
            media_id = media.id
            # 先占位为 pending，异步任务再更新，前端可据此显示"识别中"
            db.add(DetectionResult(media_id=media.id, status="pending"))

        device.last_seen_at = now_iso()
        if device.status == "offline":
            device.status = "online"
        # 位置与遥测同批写入：位置非法只丢弃位置，不影响上面已入库的数据
        # （SRS FR-041 异常处理）。放在 commit 之前，避免多一次事务。
        map_service.apply_device_location(
            db, device, meta.lat, meta.lng, meta.fix_at, meta.accuracy
        )
        db.commit()

        return {
            "record_id": reading.id,
            "media_id": media_id,
            "duplicated": False,
            "slot_events": slot_events,
        }

    except IntegrityError:
        # 并发下快速路径未命中，唯一约束兜底
        db.rollback()
        if saved_path is not None and saved_path.exists():
            saved_path.unlink(missing_ok=True)
        existing = _existing(db, device.id, meta.client_msg_id)
        if existing is None:
            raise
        return _result_of(db, existing)

    except Exception:
        db.rollback()
        if saved_path is not None and saved_path.exists():
            saved_path.unlink(missing_ok=True)
        raise


def handle_heartbeat(
    db: Session,
    device: Device,
    reported_device_id: str,
    fw_version: str | None,
    system=None,
    lat: float | None = None,
    lng: float | None = None,
    fix_at: str | None = None,
    accuracy: float | None = None,
) -> dict:
    if reported_device_id != device.device_id:
        raise AppError(ErrorCode.DEVICE_KEY_INVALID, "device_id 与密钥不匹配", 401)

    device.last_seen_at = now_iso()
    if device.status != "disabled":
        device.status = "online"
    if fw_version:
        device.fw_version = fw_version

    # 位置随心跳一起写：没装摄像头的板子也能在地图上落点（FR-041）
    map_service.apply_device_location(db, device, lat, lng, fix_at, accuracy)

    _upsert_health(db, device, system)

    db.commit()
    db.refresh(device)

    return {
        "online": device.status != "disabled",
        "server_time": now_iso(),
        "config": {
            "interval_s": device.interval_s,
            "jpeg_quality": 85,
            "enabled": device.status != "disabled",
        },
    }


def _upsert_health(db: Session, device: Device, info) -> None:
    """只保留最新一条健康快照。心跳频繁，存历史会迅速膨胀。"""
    if info is None:
        return

    health = (
        db.query(DeviceHealth).filter(DeviceHealth.device_id == device.id).first()
    )
    if health is None:
        health = DeviceHealth(device_id=device.id)
        db.add(health)

    health.cpu_temp = info.cpu_temp
    health.cpu_load_1m = info.cpu_load_1m
    health.mem_used_pct = info.mem_used_pct
    health.disk_used_pct = info.disk_used_pct
    health.uptime_s = info.uptime_s
    health.board_model = info.board_model
    health.os_version = info.os_version
    health.reported_at = now_iso()
