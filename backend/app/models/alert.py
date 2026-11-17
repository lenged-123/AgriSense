"""告警规则与告警事件实体。"""
from sqlalchemy import CheckConstraint, Float, ForeignKey, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import now_iso
from app.db.base import Base

METRICS = ("temp", "humidity", "soil_moisture", "light")
OPERATORS = (">", ">=", "<", "<=")
LEVELS = ("warn", "critical")
ALERT_STATUS = ("pending", "acked", "resolved", "dismissed")


class AlertRule(Base):
    __tablename__ = "alert_rule"
    __table_args__ = (
        CheckConstraint(
            "metric IN ('temp','humidity','soil_moisture','light')", name="ck_rule_metric"
        ),
        CheckConstraint("operator IN ('>','>=','<','<=')", name="ck_rule_operator"),
        CheckConstraint("level IN ('warn','critical')", name="ck_rule_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # NULL 表示全局规则，对所有地块生效
    plot_id: Mapped[int | None] = mapped_column(ForeignKey("plot.id"))
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    operator: Mapped[str] = mapped_column(Text, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    # 连续 N 次命中才告警，用于去抖
    consecutive: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    level: Mapped[str] = mapped_column(Text, nullable=False, default="warn")
    cooldown_min: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


class AlertEvent(Base):
    __tablename__ = "alert_event"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','acked','resolved','dismissed')", name="ck_alert_status"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("alert_rule.id"), nullable=False)
    plot_id: Mapped[int] = mapped_column(ForeignKey("plot.id"), nullable=False)
    reading_id: Mapped[int | None] = mapped_column(ForeignKey("sensor_reading.id"))
    # 冗余 metric/threshold：规则被修改或删除后，历史告警仍能自我解释
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    handled_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    handled_at: Mapped[str | None] = mapped_column(Text)
    handle_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)


# 合法状态流转，供 alert_service 校验。放在模块级，避免被当成 ORM 字段。
ALERT_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"acked", "dismissed", "resolved"},
    "acked": {"resolved"},
    "resolved": set(),
    "dismissed": set(),
}
