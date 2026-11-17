"""开发板状态：心跳携带运行指标、在线判定、断连可观测。"""
from datetime import timedelta

import pytest

from app.core.timeutil import now, to_iso


def _heartbeat(client, sample, payload=None):
    body = {"device_id": "DEV-001", "fw_version": "agent-1.0"}
    if payload:
        body.update(payload)
    return client.post(
        "/api/v1/device/heartbeat",
        headers={"X-Device-Key": sample["device_key"]},
        json=body,
    )


SYSTEM = {
    "cpu_temp": 46.5,
    "cpu_load_1m": 0.82,
    "mem_used_pct": 61.3,
    "disk_used_pct": 42.0,
    "uptime_s": 93784,
    "board_model": "QCS6490 Yupik IoT",
    "os_version": "Linux 5.4.219",
}


# ---------- 指标上报 ----------


def test_heartbeat_stores_system_info(client, sample, farmer_headers, session_factory):
    resp = _heartbeat(client, sample, {"system": SYSTEM})
    assert resp.status_code == 200

    from app.models import DeviceHealth

    s = session_factory()
    try:
        health = s.query(DeviceHealth).first()
        assert health is not None
        assert health.cpu_temp == 46.5
        assert health.cpu_load_1m == 0.82
        assert health.board_model == "QCS6490 Yupik IoT"
        assert health.reported_at is not None
    finally:
        s.close()


def test_heartbeat_without_system_still_works(client, sample):
    """老固件不报 system 也要能正常心跳。"""
    resp = _heartbeat(client, sample)
    assert resp.status_code == 200
    assert resp.json()["data"]["online"] is True


def test_heartbeat_upserts_single_row(client, sample, session_factory):
    """心跳频繁，只保留最新一条，不能每次插一条。"""
    _heartbeat(client, sample, {"system": {**SYSTEM, "cpu_temp": 40.0}})
    _heartbeat(client, sample, {"system": {**SYSTEM, "cpu_temp": 55.5}})

    from app.models import DeviceHealth

    s = session_factory()
    try:
        rows = s.query(DeviceHealth).all()
        assert len(rows) == 1
        assert rows[0].cpu_temp == 55.5
    finally:
        s.close()


@pytest.mark.parametrize(
    "bad",
    [
        {"cpu_temp": 500},
        {"cpu_temp": -100},
        {"mem_used_pct": 120},
        {"cpu_load_1m": -1},
    ],
)
def test_heartbeat_rejects_absurd_values(client, sample, bad):
    resp = _heartbeat(client, sample, {"system": bad})
    assert resp.status_code in (400, 422)


# ---------- 状态查询 ----------


def test_health_online_after_heartbeat(client, sample, farmer_headers):
    _heartbeat(client, sample, {"system": SYSTEM})
    resp = client.get("/api/v1/devices/DEV-001/health", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["state"] == "online"
    assert data["connected"] is True
    assert data["system"]["cpu_temp"] == 46.5
    assert data["offline_threshold_s"] >= 60


def test_health_offline_when_stale(client, sample, farmer_headers, session_factory):
    """心跳时间改老，状态应判为离线。"""
    from app.models import Device

    _heartbeat(client, sample)
    s = session_factory()
    try:
        dev = s.query(Device).filter_by(device_id="DEV-001").first()
        dev.last_seen_at = to_iso(now() - timedelta(hours=2))
        s.commit()
    finally:
        s.close()

    resp = client.get("/api/v1/devices/DEV-001/health", headers=farmer_headers)
    data = resp.json()["data"]
    assert data["state"] == "offline"
    assert data["connected"] is False
    assert data["seconds_since_seen"] > 3000


def test_health_offline_when_never_seen(client, sample, farmer_headers):
    """设备一台都没上报过 -> 离线，不能算在线。"""
    resp = client.get("/api/v1/devices/DEV-001/health", headers=farmer_headers)
    data = resp.json()["data"]
    assert data["state"] == "offline"
    assert data["seconds_since_seen"] is None
    assert "从未上报" not in data["state"]  # 只是确认字段结构


def test_health_disabled_device(client, sample, farmer_headers, session_factory):
    from app.models import Device

    _heartbeat(client, sample)
    s = session_factory()
    try:
        dev = s.query(Device).filter_by(device_id="DEV-001").first()
        dev.status = "disabled"
        s.commit()
    finally:
        s.close()

    resp = client.get("/api/v1/devices/DEV-001/health", headers=farmer_headers)
    assert resp.json()["data"]["state"] == "disabled"


def test_health_threshold_follows_interval(client, sample, farmer_headers, session_factory):
    """采集周期调大后，离线阈值要跟着放宽，否则会误判。"""
    from app.models import Device

    s = session_factory()
    try:
        dev = s.query(Device).filter_by(device_id="DEV-001").first()
        dev.interval_s = 600
        s.commit()
    finally:
        s.close()

    resp = client.get("/api/v1/devices/DEV-001/health", headers=farmer_headers)
    assert resp.json()["data"]["offline_threshold_s"] == 1500


def test_health_forbidden_for_other_farmer(client, sample, session_factory):
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    resp = client.get(
        "/api/v1/devices/DEV-001/health",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_health_unknown_device(client, sample, farmer_headers):
    resp = client.get("/api/v1/devices/NOPE/health", headers=farmer_headers)
    assert resp.status_code == 404


# ---------- 列表带健康摘要 ----------


def test_device_list_includes_health(client, sample, farmer_headers):
    _heartbeat(client, sample, {"system": SYSTEM})
    resp = client.get("/api/v1/devices", headers=farmer_headers)
    item = resp.json()["data"]["items"][0]
    assert "health" in item
    assert item["health"]["state"] == "online"
    assert item["health"]["system"]["mem_used_pct"] == 61.3
