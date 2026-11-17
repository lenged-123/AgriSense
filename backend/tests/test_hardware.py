"""硬件模块化验收：驱动解析、插拔检测、未知模块兜底、槽位指标落库。"""
import json

from app.core.config import settings
from app.hardware import registry
from app.hardware.drivers.generic import GenericDriver
from app.hardware.drivers.soil import SoilDriver
from tests.conftest import make_jpeg

CAPTURED_AT = "2026-11-06T20:00:00+08:00"


def _meta(slots, msg="HW-001", plot_id=1, telemetry=None):
    payload = {
        "device_id": "DEV-001",
        "plot_id": plot_id,
        "client_msg_id": msg,
        "captured_at": CAPTURED_AT,
        "slots": slots,
    }
    if telemetry is not None:
        payload["telemetry"] = telemetry
    return json.dumps(payload)


def _post(client, meta, device_key, image=None):
    files = {"image": ("f.jpg", image, "image/jpeg")} if image else None
    return client.post(
        "/api/v1/device/report",
        headers={"X-Device-Key": device_key},
        data={"meta": meta},
        files=files,
    )


# ---------- 驱动层单元测试 ----------


def test_builtin_drivers_registered():
    codes = {d.type_code for d in registry.all_types()}
    assert {"ENV_TH", "SOIL", "LIGHT", "CAM"} <= codes


def test_env_th_driver_parses_declared_metrics():
    driver = registry.get("ENV_TH")
    out = driver.parse({"temp": 24.6, "humidity": 61.2, "evil": 999})
    assert out == {"temp": 24.6, "humidity": 61.2}  # 未声明字段被丢弃


def test_driver_ignores_non_numeric_and_bool():
    driver = registry.get("ENV_TH")
    out = driver.parse({"temp": "not-a-number", "humidity": True})
    assert out == {}


def test_driver_validate_range():
    driver = SoilDriver()
    ok, _ = driver.validate({"soil_ph": 6.5})
    assert ok
    ok, reason = driver.validate({"soil_ph": 20.0})
    assert not ok and "soil_ph" in reason


def test_unknown_type_falls_back_to_generic():
    driver = registry.get("NOT_REGISTERED")
    assert isinstance(driver, GenericDriver)
    assert not registry.is_known("NOT_REGISTERED")
    # 兜底驱动原样透传数值
    assert driver.parse({"co2": 430, "pm25": 12.5, "flag": True}) == {
        "co2": 430.0,
        "pm25": 12.5,
    }


def test_generic_driver_rejects_absurd_values():
    driver = GenericDriver()
    assert driver.parse({"huge": 1e12}) == {}


# ---------- 插拔检测 ----------


def test_first_report_generates_inserted_events(client, sample, module_types, session_factory):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 24.6, "humidity": 61.2}},
        {"slot_no": 2, "module_type": "LIGHT", "module_sn": "LT-1", "status": "ok",
         "metrics": {"light": 12000}},
    ]
    resp = _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"], make_jpeg())
    assert resp.status_code == 201

    events = resp.json()["data"]["slot_events"]
    assert len(events) == 2
    assert {e["event_type"] for e in events} == {"inserted"}
    assert {e["type_code"] for e in events} == {"ENV_TH", "LIGHT"}

    from app.models import DeviceSlot, SlotEvent

    s = session_factory()
    try:
        assert s.query(DeviceSlot).count() == 2
        assert s.query(SlotEvent).filter_by(event_type="inserted").count() == 2
    finally:
        s.close()


def test_same_modules_no_duplicate_event(client, sample, module_types, session_factory):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 24.0, "humidity": 60.0}},
    ]
    _post(client, _meta(slots, msg="A", plot_id=sample["p1"].id), sample["device_key"])
    resp = _post(client, _meta(slots, msg="B", plot_id=sample["p1"].id), sample["device_key"])
    assert resp.json()["data"]["slot_events"] == []

    from app.models import SlotEvent

    s = session_factory()
    try:
        assert s.query(SlotEvent).count() == 1
    finally:
        s.close()


def test_module_replacement_generates_changed(client, sample, module_types):
    first = [
        {"slot_no": 2, "module_type": "SOIL", "module_sn": "SL-OLD", "status": "ok",
         "metrics": {"soil_moisture": 38.0}},
    ]
    second = [
        {"slot_no": 2, "module_type": "SOIL", "module_sn": "SL-NEW", "status": "ok",
         "metrics": {"soil_moisture": 39.0}},
    ]
    _post(client, _meta(first, msg="R1", plot_id=sample["p1"].id), sample["device_key"])
    resp = _post(client, _meta(second, msg="R2", plot_id=sample["p1"].id), sample["device_key"])

    events = resp.json()["data"]["slot_events"]
    assert len(events) == 1
    assert events[0]["event_type"] == "changed"
    assert events[0]["module_sn"] == "SL-NEW"


def test_slot_emptied_generates_removed(client, sample, module_types, session_factory):
    occupied = [
        {"slot_no": 3, "module_type": "LIGHT", "module_sn": "LT-1", "status": "ok",
         "metrics": {"light": 8000}},
    ]
    emptied = [{"slot_no": 3, "status": "empty"}]
    _post(client, _meta(occupied, msg="E1", plot_id=sample["p1"].id), sample["device_key"])
    resp = _post(client, _meta(emptied, msg="E2", plot_id=sample["p1"].id), sample["device_key"])

    events = resp.json()["data"]["slot_events"]
    assert len(events) == 1
    assert events[0]["event_type"] == "removed"

    from app.models import DeviceSlot

    s = session_factory()
    try:
        slot = s.query(DeviceSlot).filter_by(slot_no=3).first()
        assert slot.status == "empty"
        assert slot.module_sn is None
        assert slot.installed_at is None
    finally:
        s.close()


def test_unregistered_module_marked_unknown(client, sample, module_types, session_factory):
    """插了软件还不认识的模块：不报错，标 unknown 并保存原始指标。"""
    slots = [
        {"slot_no": 5, "module_type": "CO2_NDIR", "module_sn": "CO-1", "status": "ok",
         "metrics": {"co2": 430}},
    ]
    resp = _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])
    assert resp.status_code == 201

    from app.models import DeviceSlot, SensorReading

    s = session_factory()
    try:
        slot = s.query(DeviceSlot).filter_by(slot_no=5).first()
        assert slot.status == "unknown"
        reading = s.query(SensorReading).order_by(SensorReading.id.desc()).first()
        assert reading.extra is not None
        assert json.loads(reading.extra)["5"]["co2"] == 430.0
    finally:
        s.close()


# ---------- 指标落库 ----------


def test_metrics_split_fixed_and_extra(client, sample, module_types, session_factory):
    """四个常用指标进固定列，其余进 extra JSON —— 新增传感器不用改表。"""
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 25.5, "humidity": 58.0}},
        {"slot_no": 2, "module_type": "SOIL", "module_sn": "SL-1", "status": "ok",
         "metrics": {"soil_moisture": 37.5, "soil_ec": 860, "soil_ph": 6.4}},
    ]
    resp = _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])
    assert resp.status_code == 201

    from app.models import SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).order_by(SensorReading.id.desc()).first()
        assert reading.temp == 25.5
        assert reading.humidity == 58.0
        assert reading.soil_moisture == 37.5
        extra = json.loads(reading.extra)
        assert extra["2"]["soil_ec"] == 860.0
        assert extra["2"]["soil_ph"] == 6.4
    finally:
        s.close()


def test_slot_metrics_override_legacy_telemetry(client, sample, module_types, session_factory):
    """同时给 telemetry 与 slots 时，以模块读数为准。"""
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 30.0, "humidity": 50.0}},
    ]
    meta = _meta(slots, plot_id=sample["p1"].id, telemetry={"temp": 10.0, "humidity": 90.0})
    _post(client, meta, sample["device_key"])

    from app.models import SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).order_by(SensorReading.id.desc()).first()
        assert reading.temp == 30.0
    finally:
        s.close()


def test_out_of_range_slot_marks_reading_invalid(client, sample, module_types, session_factory):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 500.0, "humidity": 50.0}},
    ]
    _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])

    from app.models import SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).order_by(SensorReading.id.desc()).first()
        assert reading.is_valid == 0
        assert reading.temp == 500.0  # 原始值保留，不篡改
    finally:
        s.close()


def test_error_slot_metrics_ignored(client, sample, module_types, session_factory):
    """故障槽位不参与读数，但事件要留痕。"""
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "error",
         "metrics": {"temp": 99.9}, "note": "I2C 无应答"},
    ]
    resp = _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])
    assert resp.status_code == 201
    assert resp.json()["data"]["slot_events"][0]["event_type"] == "error"

    from app.models import SensorReading

    s = session_factory()
    try:
        reading = s.query(SensorReading).order_by(SensorReading.id.desc()).first()
        assert reading.temp is None
    finally:
        s.close()


# ---------- 查询接口 ----------


def test_module_types_endpoint(client, sample):
    resp = client.get("/api/v1/module-types")
    assert resp.status_code == 200
    data = resp.json()["data"]
    codes = {item["type_code"] for item in data["items"]}
    assert {"ENV_TH", "SOIL", "LIGHT", "CAM"} <= codes
    env = next(i for i in data["items"] if i["type_code"] == "ENV_TH")
    assert env["driver_key"] == "driver.env_th.v1"
    assert {m["key"] for m in env["metrics_schema"]} == {"temp", "humidity"}


def test_devices_endpoint(client, sample, module_types, farmer_headers):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 24.0, "humidity": 60.0}},
        {"slot_no": 2, "module_type": "CO2_NDIR", "module_sn": "CO-1", "status": "ok",
         "metrics": {"co2": 420}},
    ]
    token = farmer_headers["Authorization"].split(" ")[1]
    _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])

    resp = client.get("/api/v1/devices", headers=farmer_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    dev = items[0]
    assert dev["device_id"] == "DEV-001"
    assert dev["slot_count"] == 2
    assert dev["module_count"] == 2
    assert dev["unknown_module_count"] == 1


def test_slots_endpoint(client, sample, module_types, farmer_headers):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 24.0, "humidity": 60.0}},
        {"slot_no": 4, "module_type": "CAM", "module_sn": "CM-1", "status": "ok"},
    ]
    _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])

    resp = client.get("/api/v1/devices/DEV-001/slots", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["device_id"] == "DEV-001"
    assert data["occupied"] == 2
    by_no = {s["slot_no"]: s for s in data["slots"]}
    assert by_no[1]["module_name"] == "温湿度模块"
    assert by_no[1]["driver_known"] is True
    assert by_no[4]["protocol"] == "csi"


def test_slot_events_endpoint(client, sample, module_types, farmer_headers):
    slots = [
        {"slot_no": 1, "module_type": "ENV_TH", "module_sn": "TH-1", "status": "ok",
         "metrics": {"temp": 24.0, "humidity": 60.0}},
    ]
    _post(client, _meta(slots, plot_id=sample["p1"].id), sample["device_key"])

    resp = client.get("/api/v1/slot-events", headers=farmer_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) >= 1
    assert items[0]["event_cn"] == "插入"
    assert items[0]["device_id"] == "DEV-001"


def test_slots_forbidden_for_other_farmer(client, sample, module_types, session_factory):
    """设备属于地块一（farmer01），farmer02 无权查看其槽位。"""
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    resp = client.get(
        "/api/v1/devices/DEV-001/slots", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 403


def test_slots_unknown_device(client, sample, farmer_headers):
    resp = client.get("/api/v1/devices/NOPE/slots", headers=farmer_headers)
    assert resp.status_code == 404
