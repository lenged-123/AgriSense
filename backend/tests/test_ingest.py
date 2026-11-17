"""P3 阶段验收：上报链路 —— 落库、幂等、鉴权、边界校验。"""
import json

from tests.conftest import make_jpeg

CAPTURED_AT = "2026-11-06T19:20:00+08:00"


def _meta(**overrides):
    base = {
        "device_id": "DEV-001",
        "plot_id": 1,
        "client_msg_id": "MSG-001",
        "captured_at": CAPTURED_AT,
        "telemetry": {
            "temp": 24.6,
            "humidity": 61.2,
            "soil_moisture": 38.5,
            "light": 12400,
        },
        "fw_version": "sim-1.0",
    }
    base.update(overrides)
    return json.dumps(base)


def _post(client, meta, device_key, image=None):
    data = {"meta": meta}
    files = {"image": ("frame.jpg", image, "image/jpeg")} if image is not None else None
    return client.post(
        "/api/v1/device/report",
        headers={"X-Device-Key": device_key},
        data=data,
        files=files,
    )


def test_report_creates_reading(client, sample, session_factory):
    resp = _post(client, _meta(), sample["device_key"], make_jpeg())
    assert resp.status_code == 201
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["duplicated"] is False
    assert body["data"]["record_id"]
    assert body["data"]["media_id"]

    from app.models import DetectionResult, MediaFile, SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).first()
        assert reading is not None
        assert reading.temp == 24.6
        assert reading.plot_id == sample["p1"].id
        assert reading.is_valid == 1
        assert reading.server_received_at  # 双时间戳
        assert reading.captured_at == CAPTURED_AT

        media = s.query(MediaFile).first()
        assert media is not None and media.rel_path
        # 异步识别占位记录应在落库时创建，前端据此显示"识别中"
        result = s.query(DetectionResult).first()
        assert result is not None and result.status == "pending"
    finally:
        s.close()


def test_report_idempotent(client, sample, session_factory):
    """同一 client_msg_id 提交 3 次，库中只有 1 条（需求 AC-05）。"""
    img = make_jpeg()
    r1 = _post(client, _meta(), sample["device_key"], img)
    r2 = _post(client, _meta(), sample["device_key"], img)
    r3 = _post(client, _meta(), sample["device_key"], img)

    assert r1.status_code == 201
    assert r2.status_code == 200 and r2.json()["data"]["duplicated"] is True
    assert r3.status_code == 200 and r3.json()["data"]["duplicated"] is True
    assert r1.json()["data"]["record_id"] == r2.json()["data"]["record_id"]

    from app.models import SensorReading

    s = session_factory()
    try:
        assert s.query(SensorReading).count() == 1
    finally:
        s.close()


def test_report_without_image(client, sample):
    """只上报遥测、无图片时应成功，media_id 为 None。"""
    resp = _post(client, _meta(client_msg_id="MSG-NOIMG"), sample["device_key"])
    assert resp.status_code == 201
    assert resp.json()["data"]["media_id"] is None


def test_report_invalid_device_key(client, sample):
    resp = _post(client, _meta(), "wrong-key", make_jpeg())
    assert resp.status_code == 401
    assert resp.json()["code"] == 40102


def test_report_missing_key(client, sample):
    resp = client.post("/api/v1/device/report", data={"meta": _meta()})
    assert resp.status_code == 401


def test_report_device_id_mismatch(client, sample):
    """密钥对应 DEV-001，meta 声称 DEV-002 —— 应拒绝。"""
    resp = _post(client, _meta(device_id="DEV-002"), sample["device_key"], make_jpeg())
    assert resp.status_code == 401
    assert resp.json()["code"] == 40102


def test_report_plot_not_bound(client, sample):
    """设备未绑定到目标地块，应 403 拒绝。"""
    resp = _post(client, _meta(plot_id=sample["p2"].id), sample["device_key"], make_jpeg())
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_report_bad_json(client, sample):
    resp = _post(client, "{not json", sample["device_key"])
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_report_missing_required_field(client, sample):
    resp = _post(client, json.dumps({"device_id": "DEV-001"}), sample["device_key"])
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_report_bad_captured_at(client, sample):
    resp = _post(
        client, _meta(captured_at="2026/11/06 19:20"), sample["device_key"]
    )
    assert resp.status_code == 400
    assert "captured_at" in resp.json()["msg"]


def test_report_non_image_rejected(client, sample):
    """伪造扩展名的非图片内容应被 PIL 拦下（415）。"""
    resp = _post(client, _meta(), sample["device_key"], b"this is not an image")
    assert resp.status_code == 415
    assert resp.json()["code"] == 41501


def test_report_oversized_image(client, sample, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "media_max_bytes", 1024)
    resp = _post(client, _meta(), sample["device_key"], make_jpeg(400, 400))
    assert resp.status_code == 413
    assert resp.json()["code"] == 41301


def test_out_of_range_telemetry_marked_invalid(client, sample, session_factory):
    """量程越界不丢弃，标记 is_valid=0 入库，便于发现传感器故障。"""
    meta = _meta(
        client_msg_id="MSG-HOT",
        telemetry={"temp": 120.0, "humidity": 61.2, "soil_moisture": 38.5, "light": 1200},
    )
    resp = _post(client, meta, sample["device_key"])
    assert resp.status_code == 201

    from app.models import SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).filter_by(client_msg_id="MSG-HOT").first()
        assert reading is not None
        assert reading.is_valid == 0
        assert reading.temp == 120.0  # 原始值保留，不篡改
    finally:
        s.close()


def test_report_marks_device_online(client, sample, session_factory):
    assert sample["device"].status == "offline"
    _post(client, _meta(), sample["device_key"], make_jpeg())

    from app.models import Device

    s = session_factory()
    try:
        dev = s.query(Device).filter_by(device_id="DEV-001").first()
        assert dev.status == "online"
        assert dev.last_seen_at is not None
    finally:
        s.close()


def test_heartbeat_returns_config(client, sample):
    resp = client.post(
        "/api/v1/device/heartbeat",
        headers={"X-Device-Key": sample["device_key"]},
        json={"device_id": "DEV-001", "fw_version": "sim-2.0"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["online"] is True
    assert data["config"]["interval_s"] == 60
    assert data["server_time"]


def test_heartbeat_device_mismatch(client, sample):
    resp = client.post(
        "/api/v1/device/heartbeat",
        headers={"X-Device-Key": sample["device_key"]},
        json={"device_id": "DEV-999"},
    )
    assert resp.status_code == 401


def test_disabled_device_cannot_report(client, sample, session_factory):
    from app.models import Device

    s = session_factory()
    try:
        dev = s.query(Device).filter_by(device_id="DEV-001").first()
        dev.status = "disabled"
        s.commit()
    finally:
        s.close()

    resp = _post(client, _meta(), sample["device_key"], make_jpeg())
    assert resp.status_code == 401
    assert resp.json()["code"] == 40102
