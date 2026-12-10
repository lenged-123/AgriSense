"""V1.1 区域监控地图：边界维护、设备位置、数据范围隔离、断网降级的前置条件。

覆盖 SRS AC-16 / AC-18 / AC-19 的接口侧判定，
AC-17（断网降级）属前端行为，在浏览器里按 9.1 的 #/map 页面验证。
"""
import json

from tests.conftest import make_jpeg

CAPTURED_AT = "2026-11-06T19:20:00+08:00"

# 一个合法的小矩形（约 30m × 30m），四个顶点顺时针
RECT = [
    {"lat": 28.6823, "lng": 115.8561},
    {"lat": 28.6823, "lng": 115.8565},
    {"lat": 28.6819, "lng": 115.8565},
    {"lat": 28.6819, "lng": 115.8561},
]


def _meta(**overrides):
    base = {
        "device_id": "DEV-001",
        "plot_id": 1,
        "client_msg_id": "MSG-MAP-001",
        "captured_at": CAPTURED_AT,
        "telemetry": {"temp": 24.6, "humidity": 61.2},
        "fw_version": "sim-1.0",
    }
    base.update(overrides)
    return json.dumps(base)


def _post_report(client, meta, device_key):
    return client.post(
        "/api/v1/device/report",
        headers={"X-Device-Key": device_key},
        data={"meta": meta},
        files={"image": ("frame.jpg", make_jpeg(), "image/jpeg")},
    )


# --------------------------------------------------------------------------- #
# 首屏聚合与数据范围隔离（AC-18）
# --------------------------------------------------------------------------- #
def test_overview_farmer_sees_only_own_plot(client, sample, farmer_headers):
    resp = client.get("/api/v1/map/overview", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    codes = [p["code"] for p in data["plots"]]
    assert codes == ["P-A01"]
    assert "P-B01" not in codes


def test_overview_agronomist_sees_all(client, sample, agri_headers):
    data = client.get("/api/v1/map/overview", headers=agri_headers).json()["data"]
    assert {p["code"] for p in data["plots"]} == {"P-A01", "P-B01"}


def test_overview_requires_auth(client, sample):
    assert client.get("/api/v1/map/overview").status_code == 401


def test_overview_returns_map_config(client, sample, admin_headers):
    data = client.get("/api/v1/map/overview", headers=admin_headers).json()["data"]
    cfg = data["config"]
    assert cfg["provider"] == "tencent"
    assert cfg["degrade_ms"] == 5000
    # 未配置 Key 时返回空串，前端据此直接走平面示意图，而不是报错
    assert cfg["key"] == ""


# --------------------------------------------------------------------------- #
# 地块边界维护（FR-040）
# --------------------------------------------------------------------------- #
def test_admin_can_save_boundary(client, sample, admin_headers):
    resp = client.put(
        "/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": RECT}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["geo_type"] == "polygon"
    assert data["vertex_count"] == 4
    assert data["center"]["lat"] == 28.6821

    overview = client.get("/api/v1/map/overview", headers=admin_headers).json()["data"]
    plot = next(p for p in overview["plots"] if p["id"] == 1)
    assert len(plot["boundary"]) == 4
    assert plot["geo_type"] == "polygon"


def test_boundary_strips_duplicated_closing_point(client, sample, admin_headers):
    """前端画完顺手点回起点很常见，服务端剥掉而不是报错。"""
    payload = {"boundary": RECT + [RECT[0]]}
    data = client.put(
        "/api/v1/plots/1/boundary", headers=admin_headers, json=payload
    ).json()["data"]
    assert data["vertex_count"] == 4


def test_farmer_cannot_save_boundary(client, sample, farmer_headers):
    resp = client.put(
        "/api/v1/plots/1/boundary", headers=farmer_headers, json={"boundary": RECT}
    )
    assert resp.status_code == 403


def test_farmer_cannot_save_other_plot_boundary(client, sample, farmer_headers):
    """越权访问他人地块先返回 403，不泄露地块存在性。"""
    resp = client.put(
        "/api/v1/plots/2/boundary", headers=farmer_headers, json={"boundary": RECT}
    )
    assert resp.status_code == 403


def test_boundary_needs_three_points(client, sample, admin_headers):
    resp = client.put(
        "/api/v1/plots/1/boundary",
        headers=admin_headers,
        json={"boundary": RECT[:2]},
    )
    assert resp.status_code == 400
    assert "3 个" in resp.json()["msg"]


def test_boundary_rejects_self_intersection(client, sample, admin_headers):
    bowtie = [
        {"lat": 28.6820, "lng": 115.8560},
        {"lat": 28.6830, "lng": 115.8570},
        {"lat": 28.6830, "lng": 115.8560},
        {"lat": 28.6820, "lng": 115.8570},
    ]
    resp = client.put(
        "/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": bowtie}
    )
    assert resp.status_code == 400
    assert "自相交" in resp.json()["msg"]


def test_boundary_rejects_out_of_range(client, sample, admin_headers):
    far_away = [
        {"lat": 51.5074, "lng": -0.1278},  # 伦敦，不在服务范围内
        {"lat": 51.5075, "lng": -0.1277},
        {"lat": 51.5073, "lng": -0.1276},
    ]
    resp = client.put(
        "/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": far_away}
    )
    assert resp.status_code == 400
    assert "服务范围" in resp.json()["msg"]


def test_boundary_update_is_audited(client, sample, admin_headers, session_factory):
    from app.models import AuditLog

    client.put("/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": RECT})
    db = session_factory()
    try:
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "plot.boundary.update")
            .first()
        )
        assert log is not None
        assert log.result == "ok"
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 设备位置（FR-041）
# --------------------------------------------------------------------------- #
def test_device_location_from_report(client, sample, session_factory):
    resp = _post_report(
        client,
        _meta(lat=28.6821, lng=115.8563, accuracy=8.0),
        sample["device_key"],
    )
    assert resp.status_code == 201

    from app.models import Device

    db = session_factory()
    try:
        dev = db.get(Device, sample["device"].id)
        assert dev.last_lat == 28.6821
        assert dev.last_lng == 115.8563
        assert dev.loc_source == "gps"
        assert dev.loc_accuracy == 8.0
    finally:
        db.close()


def test_out_of_range_location_is_dropped_not_rejected(client, sample, session_factory):
    """坐标越界只丢位置，遥测照常入库——否则一个 GPS 抖动就能丢数据。"""
    resp = _post_report(
        client, _meta(lat=51.5074, lng=-0.1278, accuracy=8.0), sample["device_key"]
    )
    assert resp.status_code == 201
    assert resp.json()["data"]["duplicated"] is False

    from app.models import Device

    db = session_factory()
    try:
        dev = db.get(Device, sample["device"].id)
        assert dev.last_lat is None
        assert dev.loc_source != "gps"
    finally:
        db.close()


def test_low_accuracy_location_keeps_previous(client, sample, session_factory):
    _post_report(client, _meta(lat=28.6821, lng=115.8563, accuracy=8.0), sample["device_key"])
    # 第二次精度太差：应保留第一次的位置
    _post_report(
        client,
        _meta(client_msg_id="MSG-MAP-002", lat=28.6900, lng=115.8600, accuracy=250.0),
        sample["device_key"],
    )

    from app.models import Device

    db = session_factory()
    try:
        dev = db.get(Device, sample["device"].id)
        assert dev.last_lat == 28.6821
        assert dev.last_lng == 115.8563
    finally:
        db.close()


def test_heartbeat_can_carry_location(client, sample, session_factory):
    resp = client.post(
        "/api/v1/device/heartbeat",
        headers={"X-Device-Key": sample["device_key"]},
        json={
            "device_id": "DEV-001",
            "fw_version": "agent-1.0",
            "lat": 28.6779,
            "lng": 115.8558,
            "accuracy": 12.0,
        },
    )
    assert resp.status_code == 200

    from app.models import Device

    db = session_factory()
    try:
        dev = db.get(Device, sample["device"].id)
        assert dev.last_lat == 28.6779
        assert dev.loc_source == "gps"
    finally:
        db.close()


def test_admin_can_set_device_location(client, sample, admin_headers, session_factory):
    resp = client.patch(
        "/api/v1/devices/DEV-001/location",
        headers=admin_headers,
        json={"lat": 28.6810, "lng": 115.8570, "accuracy": 5.0},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["loc_source"] == "manual"

    from app.models import Device

    db = session_factory()
    try:
        dev = db.get(Device, sample["device"].id)
        assert dev.last_lat == 28.6810
        assert dev.loc_source == "manual"
    finally:
        db.close()


def test_farmer_cannot_set_device_location(client, sample, farmer_headers):
    resp = client.patch(
        "/api/v1/devices/DEV-001/location",
        headers=farmer_headers,
        json={"lat": 28.6810, "lng": 115.8570},
    )
    assert resp.status_code == 403


# --------------------------------------------------------------------------- #
# 点位渲染所需字段（FR-042）
# --------------------------------------------------------------------------- #
def test_unlocated_device_falls_back_to_plot_center(client, sample, admin_headers):
    """没上报位置的设备落在地块中心，并标记 located=false，前端据此用半透明样式。"""
    client.put("/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": RECT})
    data = client.get("/api/v1/map/overview", headers=admin_headers).json()["data"]
    dev = next(d for d in data["devices"] if d["device_id"] == "DEV-001")

    assert dev["located"] is False
    assert dev["loc_source"] in ("none", None)
    assert dev["lat"] == 28.6821  # 地块中心
    assert dev["lng"] == 115.8563


def test_device_outside_boundary_is_flagged(client, sample, admin_headers):
    """设备坐标落在地块外只打「偏离」角标，不阻断、不告警。"""
    client.put("/api/v1/plots/1/boundary", headers=admin_headers, json={"boundary": RECT})
    client.patch(
        "/api/v1/devices/DEV-001/location",
        headers=admin_headers,
        json={"lat": 28.6900, "lng": 115.8700},
    )
    data = client.get("/api/v1/map/overview", headers=admin_headers).json()["data"]
    dev = next(d for d in data["devices"] if d["device_id"] == "DEV-001")
    assert dev["off_boundary"] is True
