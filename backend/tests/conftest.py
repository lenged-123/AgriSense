"""pytest 公共夹具。

策略：每个测试用例一套全新的内存数据库（StaticPool 保证多线程共享同一连接），
不污染 data/db.sqlite3，也不依赖测试执行顺序。
"""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.models  # noqa: E402,F401  注册全部实体
from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def _fk(dbapi_conn, _rec):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


@pytest.fixture()
def db(session_factory):
    s = session_factory()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def client(session_factory):
    def _override_get_db():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    with TestClient(fastapi_app) as c:
        yield c
    fastapi_app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _disable_background_detect(monkeypatch):
    """测试中屏蔽后台识别任务。

    BackgroundTasks 会创建独立 SessionLocal（指向真实库）并尝试连推理服务，
    在单元测试里既无意义又会拖慢速度。识别逻辑由 test_detect 单独覆盖。
    """
    monkeypatch.setattr(
        "app.services.detect_service.run_detection", lambda *a, **k: None
    )


@pytest.fixture()
def sample(session_factory):
    """标准测试数据：2 个农户、1 个农技员、2 个地块、1 台设备。"""
    from app.core.security import hash_device_key, hash_password
    from app.core.timeutil import now_iso
    from app.models import Crop, Device, Plot, User

    db = session_factory()
    try:
        farmer = User(
            username="farmer01",
            password_hash=hash_password("123456"),
            display_name="张农户",
            role="farmer",
            status=1,
            created_at=now_iso(),
        )
        other = User(
            username="farmer02",
            password_hash=hash_password("123456"),
            display_name="李农户",
            role="farmer",
            status=1,
            created_at=now_iso(),
        )
        agri = User(
            username="agri01",
            password_hash=hash_password("123456"),
            display_name="王农技",
            role="agronomist",
            status=1,
            created_at=now_iso(),
        )
        disabled = User(
            username="ghost",
            password_hash=hash_password("123456"),
            display_name="停用账号",
            role="farmer",
            status=0,
            created_at=now_iso(),
        )
        admin = User(
            username="admin",
            password_hash=hash_password("123456"),
            display_name="系统管理员",
            role="admin",
            status=1,
            created_at=now_iso(),
        )
        crop = Crop(name="水稻", variety="湘两优900", growth_stage="tillering")
        db.add_all([farmer, other, agri, disabled, admin, crop])
        db.flush()

        p1 = Plot(
            code="P-A01",
            name="东区一号田",
            area_m2=1200.0,
            crop_id=crop.id,
            owner_user_id=farmer.id,
            status="active",
            created_at=now_iso(),
        )
        p2 = Plot(
            code="P-B01",
            name="西区二号田",
            area_m2=800.0,
            crop_id=crop.id,
            owner_user_id=other.id,
            status="active",
            created_at=now_iso(),
        )
        db.add_all([p1, p2])
        db.flush()

        device_key = "test-device-key-001"
        dev = Device(
            device_id="DEV-001",
            plot_id=p1.id,
            key_hash=hash_device_key(device_key),
            interval_s=60,
            status="offline",
            created_at=now_iso(),
        )
        db.add(dev)
        db.commit()

        return {
            "farmer": farmer,
            "other": other,
            "agri": agri,
            "disabled": disabled,
            "admin": admin,
            "crop": crop,
            "p1": p1,
            "p2": p2,
            "device": dev,
            "device_key": device_key,
        }
    finally:
        db.close()


def make_jpeg(width: int = 64, height: int = 48) -> bytes:
    """生成一张真实可解码的 JPEG，用于上传测试。"""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), (30, 120, 60)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def readings(session_factory, sample, tmp_path, monkeypatch):
    """在地块一上造 2 条采集记录 + 1 张图 + 1 条识别结果。

    media_root 指向 tmp_path，避免污染真实 data/media。
    """
    from app.core.config import settings as cfg
    from app.models import DetectionObject, DetectionResult, MediaFile, SensorReading

    monkeypatch.setattr(cfg, "media_root", str(tmp_path))

    rel = "2026/11/06/DEV-001/100000_seed.jpg"
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    jpeg = make_jpeg(800, 600)
    target.write_bytes(jpeg)

    db = session_factory()
    try:
        r1 = SensorReading(
            device_id=sample["device"].id,
            plot_id=sample["p1"].id,
            client_msg_id="SEED-1",
            captured_at="2026-11-06T10:00:00+08:00",
            server_received_at="2026-11-06T10:00:01+08:00",
            temp=22.0,
            humidity=65.0,
            soil_moisture=38.0,
            light=12000.0,
            is_valid=1,
        )
        r2 = SensorReading(
            device_id=sample["device"].id,
            plot_id=sample["p1"].id,
            client_msg_id="SEED-2",
            captured_at="2026-11-06T11:00:00+08:00",
            server_received_at="2026-11-06T11:00:01+08:00",
            temp=26.5,
            humidity=58.0,
            soil_moisture=36.0,
            light=30000.0,
            is_valid=1,
        )
        db.add_all([r1, r2])
        db.flush()

        media = MediaFile(
            reading_id=r1.id,
            rel_path=rel,
            width=800,
            height=600,
            nbytes=len(jpeg),
            sha256=None,
        )
        db.add(media)
        db.flush()

        result = DetectionResult(
            media_id=media.id,
            model_version="test-model",
            status="done",
            top_label="potted plant",
            top_conf=0.87,
            need_review=0,
        )
        db.add(result)
        db.flush()
        db.add(
            DetectionObject(
                result_id=result.id,
                label="potted plant",
                label_cn="盆栽植物",
                confidence=0.87,
                bbox_x=0.30,
                bbox_y=0.20,
                bbox_w=0.30,
                bbox_h=0.40,
            )
        )
        db.commit()
        return {
            "reading_low": r1.id,
            "reading_high": r2.id,
            "media": media.id,
            "result": result.id,
        }
    finally:
        db.close()


@pytest.fixture()
def farmer_headers(client, sample):
    token = client.post(
        "/api/v1/auth/login", json={"username": "farmer01", "password": "123456"}
    ).json()["data"]["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def agri_headers(client, sample):
    token = client.post(
        "/api/v1/auth/login", json={"username": "agri01", "password": "123456"}
    ).json()["data"]["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_headers(client, sample):
    token = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "123456"}
    ).json()["data"]["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def module_types(session_factory):
    """把驱动注册表里的内置类型登记进 module_type 表。

    真实系统由迁移或管理接口完成；测试里从 registry 同步，保证两边一致。
    """
    import json

    from app.hardware import registry
    from app.models import ModuleType

    db = session_factory()
    try:
        for driver in registry.all_types():
            db.add(
                ModuleType(
                    type_code=driver.type_code,
                    name=driver.name,
                    category=driver.category,
                    protocol=driver.protocol,
                    metrics_schema=json.dumps(
                        driver.metrics_schema, ensure_ascii=False
                    ),
                    driver_key=driver.driver_key,
                    description=driver.description,
                )
            )
        db.commit()
    finally:
        db.close()
