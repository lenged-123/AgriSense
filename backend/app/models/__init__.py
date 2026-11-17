"""模型汇总导入。

必须在此处导入全部实体：SQLAlchemy 靠 registry 解析 relationship 的字符串引用，
少导入一个就会出现 "expression 'X' failed to locate a name"。
"""
from app.models.alert import ALERT_TRANSITIONS, AlertEvent, AlertRule
from app.models.audit import AuditLog
from app.models.detection import DetectionObject, DetectionResult
from app.models.device import Device
from app.models.farm import Crop, Plot
from app.models.hardware import DeviceSlot, ModuleType, SlotEvent
from app.models.health import DeviceHealth
from app.models.reading import MediaFile, SensorReading
from app.models.user import ROLES, User

__all__ = [
    "ALERT_TRANSITIONS",
    "AlertEvent",
    "AlertRule",
    "AuditLog",
    "Crop",
    "DetectionObject",
    "DetectionResult",
    "Device",
    "DeviceHealth",
    "DeviceSlot",
    "MediaFile",
    "ModuleType",
    "Plot",
    "ROLES",
    "SensorReading",
    "SlotEvent",
    "User",
]
