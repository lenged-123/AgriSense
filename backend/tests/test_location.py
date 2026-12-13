from sqlalchemy import create_engine, text

from app.db.init_db import create_all

URL = "/api/v1/devices/DEV-001/location"
POINT = {"lng": 114.1, "lat": 22.5, "mode": "point"}
CIRCLE = {**POINT, "mode": "circle", "radius_m": 125}
SQUARE = [{"lng": x, "lat": y} for x, y in [(114, 22), (115, 22), (115, 23), (114, 23)]]
POLYGON = {**POINT, "mode": "polygon", "vertices": SQUARE}


def test_shapes_roundtrip(client, farmer_headers, agri_headers, admin_headers):
    for headers, shape in zip([farmer_headers, agri_headers, admin_headers], [CIRCLE, POLYGON, POINT]):
        assert client.put(URL, headers=headers, json=shape).status_code == 200
        data = client.get("/api/v1/devices", headers=farmer_headers).json()["data"]
        assert data["items"][0]["location"] == {**{"vertices": []}, **shape}


def test_invalid_shapes(client, farmer_headers):
    for bad in [
        {**POINT, "lng": 181}, {**POINT, "lat": -86}, {**POINT, "lat": True},
        {**CIRCLE, "radius_m": 0}, {**CIRCLE, "radius_m": 100001},
        {**CIRCLE, "vertices": SQUARE}, {**POINT, "mode": "circle"},
        {**POLYGON, "vertices": SQUARE[:2]}, {**POLYGON, "vertices": SQUARE * 2},
        {**POLYGON, "vertices": [SQUARE[i] for i in (0, 2, 1, 3)]},
        {**POLYGON, "vertices": [{"lng": x, "lat": x} for x in range(3)]},
    ]:
        assert client.put(URL, headers=farmer_headers, json=bad).status_code == 422


def test_location_scope(client, farmer_headers, sample, db):
    assert client.put(URL, json=POINT).status_code == 401
    assert client.put(URL.replace("DEV-001", "missing"), headers=farmer_headers, json=POINT).status_code == 404
    dev = db.merge(sample["device"])
    dev.plot_id = sample["p2"].id
    db.commit()
    assert client.put(URL, headers=farmer_headers, json=POINT).status_code == 403
    assert not client.get("/api/v1/devices", headers=farmer_headers).json()["data"]["items"]
    dev.plot_id = None
    db.commit()
    assert client.put(URL, headers=farmer_headers, json=POINT).status_code == 404


def test_map_config(client, farmer_headers, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.map_key", "")
    monkeypatch.setattr("app.core.config.settings.tencent_map_key", "demo")
    assert client.get("/api/v1/map-config").status_code == 401
    assert client.get("/api/v1/map-config", headers=farmer_headers).json()["data"] == {"key": "demo"}
    monkeypatch.setattr("app.core.config.settings.map_key", "existing")
    assert client.get("/api/v1/map-config", headers=farmer_headers).json()["data"] == {"key": "existing"}


def test_monitoring_area_preserves_regional_location(client, farmer_headers, admin_headers, db, sample):
    fix = {"lat": 28.68, "lng": 115.85}
    assert client.patch(URL, headers=admin_headers, json=fix).status_code == 200
    assert client.put(URL, headers=farmer_headers, json=CIRCLE).status_code == 200
    from app.models.device import Device
    dev = db.get(Device, sample["device"].id)
    assert (dev.last_lat, dev.last_lng, dev.loc_source) == (28.68, 115.85, "manual")
    assert dev.location["radius_m"] == 125


def test_location_migration():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE device(id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO device VALUES(17)"))
    create_all(engine)
    create_all(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id, location FROM device")).one() == (17, None)
