"""设备实体。"""
from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import now_iso
from app.db.base import Base

DEVICE_STATUS = ("online", "offline", "disabled")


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
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    @property
    def accepting_data(self) -> bool:
        return self.status != "disabled"
