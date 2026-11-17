"""采集记录与图片文件实体。"""
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import now_iso
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.detection import DetectionResult


class SensorReading(Base):
    __tablename__ = "sensor_reading"
    __table_args__ = (
        # 幂等的唯一实现：重复上报在此被数据库拦截，而不是应用层先查后插
        UniqueConstraint("device_id", "client_msg_id", name="uq_reading_msg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device.id"), nullable=False)
    # 冗余地块 ID：90% 查询是"某地块最近 N 条"，不冗余就要每次连表
    plot_id: Mapped[int] = mapped_column(ForeignKey("plot.id"), nullable=False)
    client_msg_id: Mapped[str] = mapped_column(Text, nullable=False)
    captured_at: Mapped[str] = mapped_column(Text, nullable=False)
    server_received_at: Mapped[str] = mapped_column(Text, nullable=False)
    temp: Mapped[float | None] = mapped_column(Float)
    humidity: Mapped[float | None] = mapped_column(Float)
    soil_moisture: Mapped[float | None] = mapped_column(Float)
    light: Mapped[float | None] = mapped_column(Float)
    # 模块化扩展：动态指标存 JSON，形如 {"1": {"temp": 24.6}, "2": {"co2": 430}}
    # 固定列只保留四个常用指标，其余不建列，避免每加一种传感器就改表
    extra: Mapped[str | None] = mapped_column(Text)
    is_valid: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    media: Mapped[Optional["MediaFile"]] = relationship(
        "MediaFile", back_populates="reading", uselist=False, cascade="all, delete-orphan"
    )


class MediaFile(Base):
    __tablename__ = "media_file"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reading_id: Mapped[int] = mapped_column(
        ForeignKey("sensor_reading.id"), nullable=False, unique=True
    )
    # 只存相对路径；BLOB 会让单文件膨胀到 GB 级
    rel_path: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    nbytes: Mapped[int | None] = mapped_column("bytes", Integer)
    sha256: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    reading: Mapped["SensorReading"] = relationship(
        "SensorReading", back_populates="media"
    )
    detection: Mapped[Optional["DetectionResult"]] = relationship(
        "DetectionResult", back_populates="media", uselist=False, cascade="all, delete-orphan"
    )
