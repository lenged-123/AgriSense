"""硬件模块化：模块类型字典、槽位状态、插拔事件。

设计意图：
把"设备 = 固定的温湿度+土壤+光照"改成"设备 = N 个槽位，每槽一个可插拔模块"。
模块身份由模块上的 ID 芯片提供（type_code + 序列号），软件据此识别类型并加载对应驱动。

新增一种模块只需要：
1. 在 module_type 表登记类型（type_code + metrics_schema + driver_key）；
2. 在 app/hardware/drivers/ 下加一个 driver 文件并注册。
核心代码一行不改。
"""
from typing import Optional

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import now_iso
from app.db.base import Base

SLOT_STATUS = ("empty", "ok", "error", "unknown")
EVENT_TYPES = ("inserted", "removed", "changed", "error")


class ModuleType(Base):
    """模块类型字典。驱动按 type_code 查表加载。"""

    __tablename__ = "module_type"
    __table_args__ = (
        CheckConstraint(
            "category IN ('sensor','camera','actuator')", name="ck_module_category"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type_code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False, default="sensor")
    # 物理接口：i2c / uart / 1wire / gpio / usb / csi
    protocol: Mapped[str] = mapped_column(Text, nullable=False, default="i2c")
    # 指标定义 JSON：[{"key":"temp","name":"温度","unit":"℃","min":-40,"max":80}]
    metrics_schema: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    driver_key: Mapped[str] = mapped_column(Text, nullable=False)
    min_fw: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class DeviceSlot(Base):
    """设备槽位的当前状态（快照，不是流水）。"""

    __tablename__ = "device_slot"
    __table_args__ = (
        UniqueConstraint("device_id", "slot_no", name="uq_slot_device_no"),
        CheckConstraint(
            "status IN ('empty','ok','error','unknown')", name="ck_slot_status"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), nullable=False)
    slot_no: Mapped[int] = mapped_column(Integer, nullable=False)
    module_type_id: Mapped[int | None] = mapped_column(ForeignKey("module_type.id"))
    # 模块序列号，用于识别"同一类型但换了个模块"
    module_sn: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="empty")
    note: Mapped[str | None] = mapped_column(Text)
    installed_at: Mapped[str | None] = mapped_column(Text)
    last_seen_at: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    module_type: Mapped[Optional["ModuleType"]] = relationship(  # noqa: F821
        "ModuleType", lazy="joined"
    )


class SlotEvent(Base):
    """插拔事件流水。只增不改，用于追溯"什么时候插了什么"。"""

    __tablename__ = "slot_event"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('inserted','removed','changed','error')",
            name="ck_slot_event_type",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), nullable=False)
    slot_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    module_type_id: Mapped[int | None] = mapped_column(ForeignKey("module_type.id"))
    module_sn: Mapped[str | None] = mapped_column(Text)
    # 冗余类型码：模块类型被删除后历史事件仍能读懂
    type_code: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
