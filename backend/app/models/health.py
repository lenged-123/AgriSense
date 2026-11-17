"""开发板健康指标。

板端 agent 在心跳里附带 system 字段（CPU 温度、负载、内存、磁盘、开机时长），
服务端保留最新一条快照即可 —— 这是"当前状态"查询，不是时序分析，
不需要每次心跳都插一条。真要画历史曲线，另开一张时序表。

在线判定也在这里：超过 offline_threshold 秒没有心跳就算离线，
阈值由设备上报周期推出（interval_s * 2.5），避免周期调大后误判。
"""
from sqlalchemy import Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import now_iso
from app.db.base import Base


class DeviceHealth(Base):
    __tablename__ = "device_health"
    __table_args__ = (UniqueConstraint("device_id", name="uq_health_device"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), nullable=False)

    cpu_temp: Mapped[float | None] = mapped_column(Float)
    cpu_load_1m: Mapped[float | None] = mapped_column(Float)
    mem_used_pct: Mapped[float | None] = mapped_column(Float)
    disk_used_pct: Mapped[float | None] = mapped_column(Float)
    uptime_s: Mapped[int | None] = mapped_column(Integer)

    board_model: Mapped[str | None] = mapped_column(Text)
    os_version: Mapped[str | None] = mapped_column(Text)
    reported_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)
