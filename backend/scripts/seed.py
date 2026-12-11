"""造数脚本：生成"看起来像真的"演示数据。

设计要点：
1. 温度是昼夜正弦曲线 + 噪声，不是纯随机 —— 纯随机的曲线一眼假；
2. 每个地块最近 10 条带图，便于图片墙有内容；
3. 刻意留几条低置信度识别结果，用于演示"待复核"；
4. 刻意留 1 台离线设备与 1 条误报告警，用于演示异常状态。

用法：
    python scripts/seed.py            # 已有数据则跳过
    python scripts/seed.py --reset    # 清空重建
"""
import argparse
import json
import math
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from PIL import Image, ImageDraw  # noqa: E402

from app.core.config import DATA_DIR, settings  # noqa: E402
from app.core.security import hash_device_key, hash_password  # noqa: E402
from app.core.timeutil import now, now_iso, to_iso  # noqa: E402
from app.db.init_db import create_all  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    AlertEvent,
    AlertRule,
    AuditLog,
    Crop,
    DetectionObject,
    DetectionResult,
    Device,
    MediaFile,
    Plot,
    SensorReading,
    User,
)

random.seed(42)  # 可复现

USERS = [
    ("farmer01", "张农户", "farmer"),
    ("farmer02", "李农户", "farmer"),
    ("agri01", "王农技", "agronomist"),
    ("admin", "系统管理员", "admin"),
]
PASSWORD = "123456"

CROPS = [
    ("水稻", "湘两优900", "tillering", "2026 秋"),
    ("小麦", "济麦22", "seedling", "2026 秋"),
    ("玉米", "郑单958", "jointing", "2026 夏"),
]

PLOTS = [
    ("P-A01", "东区一号田", 1200.0, 0, "farmer01", "东区靠渠"),
    ("P-A02", "东区二号田", 860.0, 1, "farmer01", "东区靠路"),
    ("P-B01", "西区一号田", 1500.0, 2, "farmer02", "西区坡地"),
    ("P-B02", "西区二号田", 640.0, 0, "farmer02", "西区闲置中"),
]

# ---- 地图演示坐标（FR-039~FR-045）----
# 全部为**虚构示范地块**，取在南昌市郊外的普通农区，不指向任何真实农户地块
# （SRS 6.2 与 R-07 的硬要求）。演示时看得到形状、认不出是哪块真田。
# 四块地按 2×2 相邻排布：现实中相邻田块才是一张图上最有说服力的样子，
# 也避免开图时四个小方块散落在画布四角、放大才看得清。
PLOT_CENTERS = {
    "P-A01": (28.68210, 115.85630),
    "P-A02": (28.68210, 115.85680),
    "P-B01": (28.68170, 115.85630),
    "P-B02": (28.68170, 115.85680),
}

# 设备相对地块中心的偏移（度），模拟 GPS 定位落在田内不同角落
DEVICE_OFFSETS = {
    "DEV-001": (0.00012, -0.00010),
    "DEV-002": (-0.00009, 0.00011),
    "DEV-003": (0.00010, 0.00009),
    "DEV-004": (-0.00012, -0.00008),
}


def rect_boundary(lat: float, lng: float, area_m2: float) -> list[list[float]]:
    """按地块面积折成近似正方形边界，顺时针 4 个顶点。"""
    side = max(20.0, math.sqrt(max(area_m2, 1.0)))
    dlat = side / 2 / 111320.0
    dlng = side / 2 / (111320.0 * math.cos(math.radians(lat)))
    return [
        [round(lat + dlat, 7), round(lng - dlng, 7)],  # 西北
        [round(lat + dlat, 7), round(lng + dlng, 7)],  # 东北
        [round(lat - dlat, 7), round(lng + dlng, 7)],  # 东南
        [round(lat - dlat, 7), round(lng - dlng, 7)],  # 西南
    ]

DEVICES = [
    ("DEV-001", "P-A01", "online", 60),
    ("DEV-002", "P-A02", "online", 60),
    ("DEV-003", "P-B01", "online", 120),
    ("DEV-004", "P-B02", "offline", 60),
]

# 演示用检测类别（COCO 预训练模型的实际输出类别）
LABELS = [
    ("potted plant", "盆栽植物"),
    ("apple", "苹果"),
    ("orange", "橙子"),
    ("broccoli", "西兰花"),
    ("carrot", "胡萝卜"),
]

ALERT_RULES = [
    (1, "temp", ">", 40.0, 1, "critical", 30),
    (1, "humidity", "<", 30.0, 2, "warn", 60),
    (3, "soil_moisture", "<", 15.0, 1, "critical", 30),
    (None, "light", ">", 90000.0, 3, "warn", 120),
]


def clear_all(db) -> None:
    """按外键依赖逆序删除。"""
    from app.models import DeviceSlot, ModuleType, SlotEvent

    for model in (
        AlertEvent,
        AlertRule,
        DetectionObject,
        DetectionResult,
        MediaFile,
        SensorReading,
        SlotEvent,
        DeviceSlot,
        ModuleType,
        Device,
        Plot,
        Crop,
        AuditLog,
        User,
    ):
        db.query(model).delete()
    db.commit()


def make_image(path: Path, caption: str, width: int = 1280, height: int = 720) -> None:
    """生成一张可解码的 JPEG，带渐变背景与文字，便于演示图片墙。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        ratio = y / height
        draw.line(
            [(0, y), (width, y)],
            fill=(int(30 + 40 * ratio), int(90 + 70 * ratio), int(45 + 30 * ratio)),
        )
    for i in range(0, width, 80):
        draw.line([(i, 0), (i, height)], fill=(40, 110, 60), width=1)
    draw.text((48, 40), caption, fill=(240, 250, 240))
    draw.text((48, 72), f"{width}x{height} synthetic frame", fill=(200, 230, 200))
    img.save(path, "JPEG", quality=85)


def gen_telemetry(dt, base_temp: float = 22.0) -> dict:
    """昼夜正弦 + 噪声。夜间温度低、光照为 0。"""
    hour = dt.hour + dt.minute / 60.0
    phase = math.sin(2 * math.pi * (hour - 9) / 24)
    temp = base_temp + 6.0 * phase + random.gauss(0, 0.35)
    humidity = 66.0 - 9.0 * phase + random.gauss(0, 1.4)
    soil = 38.0 + random.gauss(0, 1.1)
    if 6 <= hour <= 18:
        light = max(0.0, 42000 * math.sin(math.pi * (hour - 6) / 12) + random.gauss(0, 900))
    else:
        light = 0.0
    return {
        "temp": round(temp, 1),
        "humidity": round(max(0.0, min(100.0, humidity)), 1),
        "soil_moisture": round(max(0.0, min(100.0, soil)), 1),
        "light": round(max(0.0, light), 1),
    }


def build(reset: bool) -> None:
    create_all()
    db = SessionLocal()
    try:
        existing = db.query(User).count()
        if existing and not reset:
            print(f"已有 {existing} 个用户，跳过。如需重建请加 --reset")
            return
        if existing:
            print("清空旧数据 ...")
            clear_all(db)

        users: dict[str, User] = {}
        for username, display, role in USERS:
            u = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                display_name=display,
                role=role,
                status=1,
                created_at=now_iso(),
            )
            db.add(u)
            users[username] = u
        db.flush()

        crops = []
        for name, variety, stage, season in CROPS:
            c = Crop(
                name=name,
                variety=variety,
                growth_stage=stage,
                season=season,
                created_at=now_iso(),
            )
            db.add(c)
            crops.append(c)
        db.flush()

        plots: dict[str, Plot] = {}
        for code, name, area, crop_idx, owner, desc in PLOTS:
            clat, clng = PLOT_CENTERS[code]
            boundary = rect_boundary(clat, clng, area)
            p = Plot(
                code=code,
                name=name,
                area_m2=area,
                crop_id=crops[crop_idx].id,
                owner_user_id=users[owner].id,
                location_desc=desc,
                status="idle" if code == "P-B02" else "active",
                geo_type="polygon",
                center_lat=clat,
                center_lng=clng,
                boundary_json=json.dumps(boundary, ensure_ascii=False),
                geo_updated_at=now_iso(),
                geo_source="manual",
                created_at=now_iso(),
            )
            db.add(p)
            plots[code] = p
        db.flush()

        devices: dict[str, Device] = {}
        plain_keys: dict[str, str] = {}
        for device_id, plot_code, status, interval in DEVICES:
            plain = f"key-{device_id.lower()}-{random.randint(100000, 999999)}"
            clat, clng = PLOT_CENTERS[plot_code]
            dlat, dlng = DEVICE_OFFSETS.get(device_id, (0.0, 0.0))
            # 离线设备不给位置，用于演示"位置未知落在地块中心"的兜底样式
            has_loc = status != "offline"
            d = Device(
                device_id=device_id,
                plot_id=plots[plot_code].id,
                key_hash=hash_device_key(plain),
                interval_s=interval,
                status=status,
                fw_version="sim-1.0",
                last_seen_at=now_iso() if status == "online" else None,
                last_lat=round(clat + dlat, 7) if has_loc else None,
                last_lng=round(clng + dlng, 7) if has_loc else None,
                last_fix_at=now_iso() if has_loc else None,
                loc_source="gps" if has_loc else "none",
                loc_accuracy=8.0 if has_loc else None,
                created_at=now_iso(),
            )
            db.add(d)
            devices[device_id] = d
            plain_keys[device_id] = plain
        db.flush()

        # --- 模块类型登记：从驱动注册表同步，保证"库里有 = 代码认识" ---
        from app.hardware import registry
        from app.models import DeviceSlot, ModuleType, SlotEvent

        type_map: dict[str, ModuleType] = {}
        for driver in registry.all_types():
            mt = ModuleType(
                type_code=driver.type_code,
                name=driver.name,
                category=driver.category,
                protocol=driver.protocol,
                metrics_schema=json.dumps(driver.metrics_schema, ensure_ascii=False),
                driver_key=driver.driver_key,
                description=driver.description,
                created_at=now_iso(),
            )
            db.add(mt)
            type_map[driver.type_code] = mt
        db.flush()

        # --- 槽位与历史插拔事件 ---
        slot_plan = [
            (1, "ENV_TH", "TH-0001"),
            (2, "SOIL", "SL-0007"),
            (3, "LIGHT", "LT-0012"),
            (4, "CAM", "CM-0003"),
        ]
        installed_at = to_iso(now() - timedelta(days=3))
        for device_id, device in devices.items():
            plan = [(1, None, None)] if device.status == "offline" else slot_plan
            for slot_no, type_code, sn in plan:
                mt = type_map.get(type_code) if type_code else None
                db.add(
                    DeviceSlot(
                        device_id=device.id,
                        slot_no=slot_no,
                        module_type_id=mt.id if mt else None,
                        module_sn=sn,
                        status="ok" if mt else "empty",
                        installed_at=installed_at if mt else None,
                        last_seen_at=installed_at if mt else None,
                        updated_at=installed_at,
                    )
                )
                if mt:
                    db.add(
                        SlotEvent(
                            device_id=device.id,
                            slot_no=slot_no,
                            event_type="inserted",
                            module_type_id=mt.id,
                            module_sn=sn,
                            type_code=type_code,
                            detail="开局安装",
                            created_at=installed_at,
                        )
                    )
        db.flush()

        # 造一条"更换模块"事件，用于演示事件流水
        dev2 = devices.get("DEV-002")
        if dev2 is not None:
            changed_at = to_iso(now() - timedelta(days=1))
            slot2 = (
                db.query(DeviceSlot)
                .filter(DeviceSlot.device_id == dev2.id, DeviceSlot.slot_no == 2)
                .first()
            )
            if slot2 is not None:
                slot2.module_sn = "SL-0031"
                slot2.updated_at = changed_at
                db.add(
                    SlotEvent(
                        device_id=dev2.id,
                        slot_no=2,
                        event_type="changed",
                        module_type_id=slot2.module_type_id,
                        module_sn="SL-0031",
                        type_code="SOIL",
                        detail="探头老化更换",
                        created_at=changed_at,
                    )
                )
        db.commit()

        # 过去 7 天，每小时 1 条
        end = now().replace(minute=0, second=0, microsecond=0)
        total = 0
        per_device: dict[str, list[SensorReading]] = {k: [] for k in devices}
        for device_id, device in devices.items():
            if device.status == "offline":
                continue
            base_temp = 22.0 + random.uniform(-1.5, 1.5)
            for hour_offset in range(7 * 24, -1, -1):
                dt = end - timedelta(hours=hour_offset)
                tele = gen_telemetry(dt, base_temp)
                reading = SensorReading(
                    device_id=device.id,
                    plot_id=device.plot_id,
                    client_msg_id=f"{device_id}-{dt:%Y%m%d%H%M}",
                    captured_at=to_iso(dt),
                    server_received_at=to_iso(dt),
                    temp=tele["temp"],
                    humidity=tele["humidity"],
                    soil_moisture=tele["soil_moisture"],
                    light=tele["light"],
                    is_valid=1,
                    created_at=to_iso(dt),
                )
                db.add(reading)
                per_device[device_id].append(reading)
                total += 1
            # 每台在线设备最后 12 条带图
            db.flush()
            for reading in per_device[device_id][-12:]:
                dt = datetime.fromisoformat(reading.captured_at)
                rel = f"{dt:%Y/%m/%d}/{device_id}/{dt:%H%M%S}_seed.jpg"
                make_image(settings.media_path / rel, f"{device.device_id} {dt:%Y-%m-%d %H:%M}")
                media = MediaFile(
                    reading_id=reading.id,
                    rel_path=rel,
                    width=1280,
                    height=720,
                    nbytes=(settings.media_path / rel).stat().st_size,
                    sha256=None,
                    created_at=reading.captured_at,
                )
                db.add(media)
                db.flush()

                label, label_cn = random.choice(LABELS)
                # 刻意留一部分低置信度，用于演示"待复核"
                conf = round(random.choice([0.88, 0.76, 0.62, 0.41, 0.38]), 2)
                result = DetectionResult(
                    media_id=media.id,
                    model_version="yolo11n-coco",
                    status="done",
                    top_label=label,
                    top_conf=conf,
                    need_review=1 if conf < settings.conf_threshold else 0,
                    created_at=reading.captured_at,
                )
                db.add(result)
                db.flush()
                db.add(
                    DetectionObject(
                        result_id=result.id,
                        label=label,
                        label_cn=label_cn,
                        confidence=conf,
                        bbox_x=round(random.uniform(0.15, 0.35), 3),
                        bbox_y=round(random.uniform(0.15, 0.35), 3),
                        bbox_w=round(random.uniform(0.2, 0.35), 3),
                        bbox_h=round(random.uniform(0.2, 0.4), 3),
                    )
                )
        db.commit()
        print(f"采集记录 {total} 条，图片 {db.query(MediaFile).count()} 张")

        rules: list[AlertRule] = []
        for plot_idx, metric, op, threshold, consecutive, level, cooldown in ALERT_RULES:
            r = AlertRule(
                plot_id=plots[list(plots)[plot_idx - 1]].id if plot_idx else None,
                metric=metric,
                operator=op,
                threshold=threshold,
                consecutive=consecutive,
                level=level,
                cooldown_min=cooldown,
                enabled=1,
                created_at=now_iso(),
            )
            db.add(r)
            rules.append(r)
        db.flush()

        # 构造 5 条告警：2 待处理、1 已确认、1 已处置、1 误报关闭
        sample_readings = db.query(SensorReading).order_by(SensorReading.id.desc()).limit(5).all()
        plans = [
            ("pending", None, None),
            ("pending", None, None),
            ("acked", users["agri01"].id, None),
            ("resolved", users["agri01"].id, "已开渠降温，复测 26℃ 正常"),
            ("dismissed", users["farmer01"].id, "传感器短路，已更换，判定误报"),
        ]
        for reading, (status, handler, note) in zip(sample_readings, plans):
            ev = AlertEvent(
                rule_id=rules[0].id,
                plot_id=reading.plot_id,
                reading_id=reading.id,
                metric="temp",
                level="critical",
                trigger_value=round(40.5 + random.uniform(0, 3), 1),
                threshold=40.0,
                message=None,
                status=status,
                handled_by=handler,
                handled_at=now_iso() if handler else None,
                handle_note=note,
                created_at=reading.captured_at,
            )
            ev.message = f"温度 {ev.trigger_value}℃ 超过阈值 40.0℃"
            db.add(ev)
        db.commit()

        print("--- 演示账号（口令均为 %s）---" % PASSWORD)
        for username, display, role in USERS:
            print(f"  {username:10s} {role:12s} {display}")
        print("--- 设备密钥（仅此处展示一次）---")
        for device_id, key in plain_keys.items():
            print(f"  {device_id}  {key}")

        # 开发便利：供 smoke_test / 模拟采集端读取。生产环境应改用管理接口下发。
        key_file = DATA_DIR / "seed_device_keys.json"
        key_file.write_text(
            json.dumps(plain_keys, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  密钥已写入 {key_file}（仅开发环境使用）")
        print(f"--- 汇总：用户 {db.query(User).count()} / 地块 {db.query(Plot).count()} "
              f"/ 设备 {db.query(Device).count()} / 记录 {db.query(SensorReading).count()} "
              f"/ 图片 {db.query(MediaFile).count()} / 告警 {db.query(AlertEvent).count()} ---")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="清空并重建")
    args = parser.parse_args()
    build(args.reset)
