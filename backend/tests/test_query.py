"""P5 阶段验收：查询接口 —— 详情聚合、时序聚合、图片墙、权限隔离。"""


def test_list_plots_scoped_to_owner(client, sample, readings, farmer_headers):
    resp = client.get("/api/v1/plots", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    ids = [item["id"] for item in data["items"]]
    assert ids == [sample["p1"].id]  # 农户只见自己的地块
    assert data["total"] == 1


def test_list_plots_agronomist_sees_all(client, sample, readings, agri_headers):
    resp = client.get("/api/v1/plots", headers=agri_headers)
    ids = sorted(item["id"] for item in resp.json()["data"]["items"])
    assert ids == sorted([sample["p1"].id, sample["p2"].id])


def test_plot_detail_aggregates_first_screen(client, sample, readings, farmer_headers):
    """一个请求返回详情页首屏全部数据（plot / devices / latest_reading / detection）。"""
    resp = client.get(f"/api/v1/plots/{sample['p1'].id}", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]

    assert data["plot"]["code"] == "P-A01"
    assert data["plot"]["crop"]["name"] == "水稻"
    assert len(data["devices"]) == 1

    reading = data["latest_reading"]
    assert reading["temp"] == 26.5  # 取最新一条（11:00 而非 10:00）
    assert reading["is_valid"] is True

    detection = data["latest_detection"]
    assert detection["status"] == "done"
    assert detection["top_label"] == "potted plant"
    assert detection["top_label_cn"] == "盆栽植物"
    assert len(detection["objects"]) == 1
    bbox = detection["objects"][0]["bbox"]
    # 归一化坐标必须落在 0~1
    assert 0 <= bbox["x"] <= 1 and 0 <= bbox["w"] <= 1


def test_plot_detail_forbidden_for_other_farmer(client, sample, readings, farmer_headers):
    """农户访问他人地块必须 403，且不返回任何数据字段。"""
    resp = client.get(f"/api/v1/plots/{sample['p2'].id}", headers=farmer_headers)
    assert resp.status_code == 403
    body = resp.json()
    assert body["code"] == 40301
    assert body["data"] is None


def test_plot_detail_not_found(client, sample, readings, farmer_headers):
    resp = client.get("/api/v1/plots/99999", headers=farmer_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401


def test_plot_detail_requires_login(client, sample, readings):
    resp = client.get(f"/api/v1/plots/{sample['p1'].id}")
    assert resp.status_code == 401


def test_timeseries_hourly(client, sample, readings, farmer_headers):
    resp = client.get(
        f"/api/v1/plots/{sample['p1'].id}/timeseries",
        headers=farmer_headers,
        params={
            "from": "2026-11-06T00:00:00+08:00",
            "to": "2026-11-06T23:59:59+08:00",
            "granularity": "hour",
        },
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["granularity"] == "hour"
    assert len(data["points"]) == 2
    assert data["points"][0]["ts"] == "2026-11-06T10"
    assert data["points"][0]["temp"] == 22.0
    assert data["points"][1]["temp"] == 26.5


def test_timeseries_raw(client, sample, readings, farmer_headers):
    resp = client.get(
        f"/api/v1/plots/{sample['p1'].id}/timeseries",
        headers=farmer_headers,
        params={
            "from": "2026-11-06T00:00:00+08:00",
            "to": "2026-11-06T23:59:59+08:00",
            "granularity": "raw",
            "metrics": "temp,humidity",
        },
    )
    data = resp.json()["data"]
    assert data["granularity"] == "raw"
    assert len(data["points"]) == 2
    assert set(data["points"][0]) == {"ts", "temp", "humidity"}


def test_timeseries_only_selected_metrics(client, sample, readings, farmer_headers):
    resp = client.get(
        f"/api/v1/plots/{sample['p1'].id}/timeseries",
        headers=farmer_headers,
        params={
            "from": "2026-11-06T00:00:00+08:00",
            "to": "2026-11-06T23:59:59+08:00",
            "granularity": "raw",
            "metrics": "temp",
        },
    )
    assert set(resp.json()["data"]["points"][0]) == {"ts", "temp"}


def test_timeseries_bad_time_format(client, sample, readings, farmer_headers):
    resp = client.get(
        f"/api/v1/plots/{sample['p1'].id}/timeseries",
        headers=farmer_headers,
        params={"from": "2026/11/06", "to": "2026/11/07"},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_timeseries_empty_range(client, sample, readings, farmer_headers):
    """时间范围内无数据时返回空点集，而不是报错。"""
    resp = client.get(
        f"/api/v1/plots/{sample['p1'].id}/timeseries",
        headers=farmer_headers,
        params={"from": "2020-01-01T00:00:00+08:00", "to": "2020-01-02T00:00:00+08:00"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["points"] == []


def test_media_list(client, sample, readings, farmer_headers):
    resp = client.get(f"/api/v1/plots/{sample['p1'].id}/media", headers=farmer_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["detection"]["status"] == "done"
    assert items[0]["detection"]["object_count"] == 1
    assert items[0]["thumb_url"].endswith("thumb=1")


def test_media_file_accessible_to_owner(client, sample, readings, farmer_headers):
    resp = client.get(
        f"/api/v1/media/{readings['media']}/file", headers=farmer_headers
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/jpeg")
    assert len(resp.content) > 0


def test_media_thumb_is_resized(client, sample, readings, farmer_headers):
    """缩略图最长边不超过 320，原图保持原尺寸。"""
    import io

    from PIL import Image

    full = client.get(f"/api/v1/media/{readings['media']}/file", headers=farmer_headers)
    assert full.status_code == 200
    with Image.open(io.BytesIO(full.content)) as img:
        assert img.size == (800, 600)

    thumb = client.get(
        f"/api/v1/media/{readings['media']}/file", headers=farmer_headers, params={"thumb": 1}
    )
    assert thumb.status_code == 200
    with Image.open(io.BytesIO(thumb.content)) as img:
        assert max(img.size) <= 320


def test_media_file_forbidden_for_other_farmer(client, sample, readings, session_factory):
    """越权访问图片必须 403，且不返回任何图片字节。"""
    from app.models import User

    s = session_factory()
    try:
        s.query(User).filter_by(username="farmer02").first()
    finally:
        s.close()

    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer02", "password": "123456"}
    ).json()["data"]["token"]
    resp = client.get(
        f"/api/v1/media/{readings['media']}/file",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_dashboard_overview(client, sample, readings, farmer_headers):
    resp = client.get("/api/v1/dashboard/overview", headers=farmer_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]

    stat = data["stat"]
    assert stat["plot_count"] == 1
    assert stat["device_total"] == 1
    assert len(data["plots"]) == 1
    assert data["plots"][0]["latest_temp"] == 26.5
    assert data["plots"][0]["latest_thumb_url"].startswith("/api/v1/media/")
    assert isinstance(data["recent_alerts"], list)


def test_detections_list(client, sample, readings, farmer_headers):
    resp = client.get("/api/v1/detections", headers=farmer_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["top_label"] == "potted plant"
    assert items[0]["plot_name"] == "东区一号田"


def test_detections_filter_by_plot_of_other_user(client, sample, readings, farmer_headers):
    """按他人地块过滤不报错，但结果为空（数据范围已限制）。"""
    resp = client.get(
        "/api/v1/detections", headers=farmer_headers, params={"plot_id": sample["p2"].id}
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["items"] == []
