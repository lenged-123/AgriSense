"""告警：规则评估、去抖、冷却抑制、状态流转。"""
import logging
from datetime import timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.errors import raise_forbidden, raise_not_found, raise_param
from app.core.timeutil import now, now_iso, to_iso
from app.models.alert import ALERT_TRANSITIONS, AlertEvent, AlertRule
from app.models.farm import Plot
from app.models.reading import SensorReading
from app.models.user import User

logger = logging.getLogger(__name__)

METRIC_CN = {
    "temp": "温度",
    "humidity": "湿度",
    "soil_moisture": "土壤含水率",
    "light": "光照",
}
METRIC_UNIT = {
    "temp": "℃",
    "humidity": "%RH",
    "soil_moisture": "%",
    "light": "lux",
}
METRIC_VALUE_KEY = {
    "temp": "temp",
    "humidity": "humidity",
    "soil_moisture": "soil_moisture",
    "light": "light",
}


def _hit(value: float, operator: str, threshold: float) -> bool:
    if operator == ">":
        return value > threshold
    if operator == ">=":
        return value >= threshold
    if operator == "<":
        return value < threshold
    if operator == "<=":
        return value <= threshold
    return False


def evaluate(db: Session, reading: SensorReading) -> list[AlertEvent]:
    """对一条采集记录评估全部适用的规则。

    跳过无效数据：传感器故障导致的越界不应产生业务告警，
    否则一次短路就能刷满告警中心。
    """
    if reading.is_valid == 0:
        return []

    rules = (
        db.query(AlertRule)
        .filter(
            AlertRule.enabled == 1,
            or_(AlertRule.plot_id == reading.plot_id, AlertRule.plot_id.is_(None)),
        )
        .all()
    )

    created: list[AlertEvent] = []
    for rule in rules:
        value = getattr(reading, METRIC_VALUE_KEY.get(rule.metric, ""), None)
        if value is None or not _hit(float(value), rule.operator, rule.threshold):
            continue

        # 连续 N 次命中才告警（去抖）
        if rule.consecutive > 1:
            recent = (
                db.query(SensorReading)
                .filter(SensorReading.plot_id == reading.plot_id)
                .order_by(SensorReading.captured_at.desc(), SensorReading.id.desc())
                .limit(rule.consecutive)
                .all()
            )
            if len(recent) < rule.consecutive:
                continue
            if not all(
                _hit(
                    float(getattr(r, METRIC_VALUE_KEY[rule.metric])),
                    rule.operator,
                    rule.threshold,
                )
                for r in recent
                if getattr(r, METRIC_VALUE_KEY[rule.metric]) is not None
            ):
                continue

        # 冷却期抑制：同规则在冷却窗口内不重复告警
        since = to_iso(now() - timedelta(minutes=rule.cooldown_min))
        duplicated = (
            db.query(AlertEvent)
            .filter(AlertEvent.rule_id == rule.id, AlertEvent.created_at >= since)
            .first()
        )
        if duplicated is not None:
            continue

        unit = METRIC_UNIT.get(rule.metric, "")
        event = AlertEvent(
            rule_id=rule.id,
            plot_id=reading.plot_id,
            reading_id=reading.id,
            metric=rule.metric,
            level=rule.level,
            trigger_value=float(value),
            threshold=rule.threshold,
            message=(
                f"{METRIC_CN.get(rule.metric, rule.metric)} {value}{unit} "
                f"{_op_cn(rule.operator)}阈值 {rule.threshold}{unit}"
            ),
            status="pending",
            created_at=now_iso(),
        )
        db.add(event)
        created.append(event)

    if created:
        db.commit()
        logger.info("生成 %s 条告警", len(created))
    return created


def _op_cn(operator: str) -> str:
    return {
        ">": "超过",
        ">=": "达到或超过",
        "<": "低于",
        "<=": "达到或低于",
    }.get(operator, operator)


def serialize(event: AlertEvent, plot_name: str | None = None) -> dict:
    return {
        "id": event.id,
        "rule_id": event.rule_id,
        "plot_id": event.plot_id,
        "plot_name": plot_name,
        "metric": event.metric,
        "metric_cn": METRIC_CN.get(event.metric, event.metric),
        "level": event.level,
        "trigger_value": event.trigger_value,
        "threshold": event.threshold,
        "unit": METRIC_UNIT.get(event.metric, ""),
        "message": event.message,
        "status": event.status,
        "created_at": event.created_at,
        "handled_by": event.handled_by,
        "handled_at": event.handled_at,
        "handle_note": event.handle_note,
    }


def patch(db: Session, user: User, alert_id: int, new_status: str, note: str | None) -> AlertEvent:
    event = db.get(AlertEvent, alert_id)
    if event is None:
        raise_not_found("告警不存在")

    plot = db.get(Plot, event.plot_id)
    if plot is None:
        raise_not_found("告警所属地块不存在")
    if user.role not in ("agronomist", "admin") and plot.owner_user_id != user.id:
        raise_forbidden()

    if new_status not in ALERT_TRANSITIONS:
        raise_param(f"非法状态: {new_status}")
    if new_status not in ALERT_TRANSITIONS.get(event.status, set()):
        raise_param(f"当前状态 {event.status} 不能流转到 {new_status}")

    event.status = new_status
    event.handled_by = user.id
    event.handled_at = now_iso()
    if note:
        event.handle_note = note
    db.commit()
    db.refresh(event)
    return event
