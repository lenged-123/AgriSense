"""识别结果与检出目标实体。"""
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Float, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutil import now_iso
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.reading import MediaFile


class DetectionResult(Base):
    __tablename__ = "detection_result"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','done','failed','reviewed')",
            name="ck_detection_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    media_id: Mapped[int] = mapped_column(
        ForeignKey("media_file.id"), nullable=False, unique=True
    )
    model_version: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    top_label: Mapped[str | None] = mapped_column(Text)
    top_conf: Mapped[float | None] = mapped_column(Float)
    need_review: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 人工复核结论。刻意与 top_label 分开存：模型原始判定不能被覆盖，
    # 否则事后无法评估模型准确率，也说不清是谁改的。
    reviewed_label: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    reviewed_at: Mapped[str | None] = mapped_column(Text)
    error_msg: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    media: Mapped["MediaFile"] = relationship("MediaFile", back_populates="detection")
    objects: Mapped[list["DetectionObject"]] = relationship(
        "DetectionObject",
        back_populates="result",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class DetectionObject(Base):
    __tablename__ = "detection_object"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    result_id: Mapped[int] = mapped_column(
        ForeignKey("detection_result.id"), nullable=False
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    label_cn: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    # 归一化 0~1 坐标：前端按当前渲染尺寸乘宽高即可，避免缩放错位
    bbox_x: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_w: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_h: Mapped[float] = mapped_column(Float, nullable=False)

    result: Mapped["DetectionResult"] = relationship(
        "DetectionResult", back_populates="objects"
    )
