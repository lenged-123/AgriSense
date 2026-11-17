"""P7 阶段验收：告警规则评估、去抖、冷却抑制、状态机。"""
import pytest

from app.core.timeutil import now_iso, to_iso, now
from datetime import timedelta


def _reading(session_factory, sample, *, temp, valid=1, msg="R-1", minutes_ago=0):
    from app.models import SensorReading

    db = session_factory()
    try:
        captured = to_iso(now() - timedelta(minutes=minutes_ago))
        r = SensorReading(
            device_id=sample["device"].id,
            plot_id=sample["p1"].id,
            client_msg_id=msg,
            captured_at=captured,
            server_received_at=captured,
            temp=temp,
            humidity=60.0,
            soil_moisture=35.0,
            light=10000.0,
            is_valid=valid,
        )
        db.add(r)
        db.commit()
        db.refresh(r)
        return r.id
    finally:
        db.close()


def _rule(session_factory, sample, *, metric="temp", op=">", threshold=40.0, consecutive=1, cooldown=30):
    from app.models import AlertRule

    db = session_factory()
    try:
        rule = AlertRule(
            plot_id=sample["p1"].id,
            metric=metric,
            operator=op,
            threshold=threshold,
            consecutive=consecutive,
            level="critical",
            cooldown_min=cooldown,
            enabled=1,
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)
        return rule.id
    finally:
        db.close()


def test_rule_triggers_alert(session_factory, sample):
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample)
    rid = _reading(session_factory, sample, temp=41.2)

    db = session_factory()
    try:
        reading = db.get(SensorReading, rid)
        created = alert_service.evaluate(db, reading)
        assert len(created) == 1
        event = created[0]
        assert event.level == "critical"
        assert event.trigger_value == 41.2
        assert "41.2" in event.message
        assert event.status == "pending"
    finally:
        db.close()


def test_rule_not_triggered_below_threshold(session_factory, sample):
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample, threshold=40.0)
    rid = _reading(session_factory, sample, temp=39.9)

    db = session_factory()
    try:
        created = alert_service.evaluate(db, db.get(SensorReading, rid))
        assert created == []
    finally:
        db.close()


def test_invalid_reading_does_not_alert(session_factory, sample):
    """传感器故障导致的越界不应产生业务告警，否则一次短路就刷满告警中心。"""
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample)
    rid = _reading(session_factory, sample, temp=120.0, valid=0)

    db = session_factory()
    try:
        created = alert_service.evaluate(db, db.get(SensorReading, rid))
        assert created == []
    finally:
        db.close()


def test_cooldown_suppresses_duplicate(session_factory, sample):
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample, cooldown=30)
    rid1 = _reading(session_factory, sample, temp=45.0, msg="R-A", minutes_ago=10)
    rid2 = _reading(session_factory, sample, temp=46.0, msg="R-B", minutes_ago=5)

    db = session_factory()
    try:
        first = alert_service.evaluate(db, db.get(SensorReading, rid1))
        second = alert_service.evaluate(db, db.get(SensorReading, rid2))
        assert len(first) == 1
        assert second == []  # 冷却期内不重复
    finally:
        db.close()


def test_consecutive_requires_multiple_hits(session_factory, sample):
    """连续 2 次命中才告警：单次越界不触发。"""
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample, consecutive=2, cooldown=0)
    _reading(session_factory, sample, temp=20.0, msg="C-1", minutes_ago=30)
    rid = _reading(session_factory, sample, temp=45.0, msg="C-2", minutes_ago=20)

    db = session_factory()
    try:
        created = alert_service.evaluate(db, db.get(SensorReading, rid))
        assert created == []  # 上一次不满足
    finally:
        db.close()


def test_global_rule_applies_to_all_plots(session_factory, sample, client, agri_headers):
    """plot_id 为 NULL 的全局规则对所有地块生效。"""
    from app.models import AlertRule, SensorReading
    from app.services import alert_service

    db = session_factory()
    try:
        db.add(
            AlertRule(
                plot_id=None,
                metric="temp",
                operator=">",
                threshold=40.0,
                consecutive=1,
                level="warn",
                cooldown_min=0,
                enabled=1,
            )
        )
        db.commit()
    finally:
        db.close()

    rid = _reading(session_factory, sample, temp=42.0)
    db = session_factory()
    try:
        created = alert_service.evaluate(db, db.get(SensorReading, rid))
        assert len(created) == 1
    finally:
        db.close()


def test_alert_list_and_serialization(session_factory, sample, client, agri_headers):
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample)
    rid = _reading(session_factory, sample, temp=41.5)
    db = session_factory()
    try:
        alert_service.evaluate(db, db.get(SensorReading, rid))
    finally:
        db.close()

    resp = client.get("/api/v1/alerts", headers=agri_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    item = items[0]
    assert item["metric_cn"] == "温度"
    assert item["unit"] == "℃"
    assert item["plot_name"] == "东区一号田"
    assert item["status"] == "pending"


def _create_alert(session_factory, sample):
    from app.models import SensorReading
    from app.services import alert_service

    _rule(session_factory, sample)
    rid = _reading(session_factory, sample, temp=41.0)
    db = session_factory()
    try:
        created = alert_service.evaluate(db, db.get(SensorReading, rid))
        return created[0].id
    finally:
        db.close()


def test_patch_alert_legal_transition(session_factory, sample, client, agri_headers):
    alert_id = _create_alert(session_factory, sample)

    r1 = client.patch(
        f"/api/v1/alerts/{alert_id}",
        headers=agri_headers,
        json={"status": "acked"},
    )
    assert r1.status_code == 200
    assert r1.json()["data"]["status"] == "acked"

    r2 = client.patch(
        f"/api/v1/alerts/{alert_id}",
        headers=agri_headers,
        json={"status": "resolved", "handle_note": "已开渠降温"},
    )
    assert r2.status_code == 200
    data = r2.json()["data"]
    assert data["status"] == "resolved"
    assert data["handle_note"] == "已开渠降温"
    assert data["handled_at"] is not None


def test_patch_alert_illegal_transition(session_factory, sample, client, agri_headers):
    """resolved 是终态，不能再改成 acked。"""
    alert_id = _create_alert(session_factory, sample)
    client.patch(
        f"/api/v1/alerts/{alert_id}", headers=agri_headers, json={"status": "resolved"}
    )
    resp = client.patch(
        f"/api/v1/alerts/{alert_id}", headers=agri_headers, json={"status": "acked"}
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_patch_alert_forbidden_for_other_farmer(session_factory, sample, client):
    alert_id = _create_alert(session_factory, sample)
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    resp = client.patch(
        f"/api/v1/alerts/{alert_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "acked"},
    )
    assert resp.status_code == 403


def test_patch_alert_invalid_status_value(session_factory, sample, client, agri_headers):
    alert_id = _create_alert(session_factory, sample)
    resp = client.patch(
        f"/api/v1/alerts/{alert_id}", headers=agri_headers, json={"status": "deleted"}
    )
    assert resp.status_code == 422 or resp.status_code == 400


def test_patch_missing_alert(client, sample, agri_headers):
    resp = client.patch(
        "/api/v1/alerts/99999", headers=agri_headers, json={"status": "acked"}
    )
    assert resp.status_code == 404
