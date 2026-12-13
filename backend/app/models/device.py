"""设备实体。"""
from sqlalchemy import JSON, CheckConstraint, Float, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import now_iso
from app.db.base import Base

DEVICE_STATUS = ("online", "offline", "disabled")
LOC_SOURCES = ("gps", "manual", "none")


class Device(Base):
    __tablename__ = "device"
    __table_args__ = (
        CheckConstraint(
            "status IN ('online','offline','disabled')", name="ck_device_status"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    plot_id: Mapped[int | None] = mapped_column(ForeignKey("plot.id"))
    # 只存 SHA-256 摘要，明文仅在创建时返回一次
    key_hash: Mapped[str] = mapped_column(Text, nullable=False)
    fw_version: Mapped[str | None] = mapped_column(Text)
    interval_s: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="offline")
    last_seen_at: Mapped[str | None] = mapped_column(Text)
    # 监测点和范围独立于区域地图的实时 GPS 定位。
    location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    # ---- 最新位置（区域监控地图，FR-041）----
    # 只覆盖写最新值，不保留轨迹：轨迹属位置数据最小化红线之外（SRS R-01/R-07）。
    last_lat: Mapped[float | None] = mapped_column(Float)
    last_lng: Mapped[float | None] = mapped_column(Float)
    last_fix_at: Mapped[str | None] = mapped_column(Text)
    loc_source: Mapped[str | None] = mapped_column(Text, default="none")
    loc_accuracy: Mapped[float | None] = mapped_column(Float)

    @property
    def accepting_data(self) -> bool:
        return self.status != "disabled"
