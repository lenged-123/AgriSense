"""作物档案与地块实体。"""
from typing import Optional

from sqlalchemy import CheckConstraint, Float, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import now_iso
from app.db.base import Base

GROWTH_STAGES = ("seedling", "tillering", "jointing", "heading", "maturity")


class Crop(Base):
    __tablename__ = "crop"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    variety: Mapped[str | None] = mapped_column(Text)
    growth_stage: Mapped[str | None] = mapped_column(Text)
    season: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class Plot(Base):
    __tablename__ = "plot"
    __table_args__ = (
        CheckConstraint("status IN ('active','idle','archived')", name="ck_plot_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    area_m2: Mapped[float | None] = mapped_column(Float)
    crop_id: Mapped[int | None] = mapped_column(ForeignKey("crop.id"))
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    location_desc: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    crop: Mapped[Optional["Crop"]] = relationship("Crop", lazy="joined")
    owner: Mapped[Optional["User"]] = relationship("User", lazy="joined")  # noqa: F821
