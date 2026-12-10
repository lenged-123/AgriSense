"""模拟采集端。

作用：在开发板和真实传感器到位之前，替代硬件产生符合契约的上报流量。
它只依赖 HTTP 契约，不 import 任何后端代码 —— 将来换成板端脚本时，
服务端与前端一行都不用改。

用法：
    python collector.py                          # 每 10 秒上报一次
    python collector.py --interval 3             # 3 秒一次，演示用
    python collector.py --inject anomaly         # 每 5 次注入一个越界值，触发告警
    python collector.py --fail-first 3           # 前 3 次故意失败并缓存，验证断网补传
    python collector.py --source images --images-dir ./frames

图片源：
    synthetic  自动生成渐变图（默认，无依赖）
    images     从指定目录轮询取图
    camera     USB 摄像头抓帧（需要 opencv-python）
"""
import argparse
import io
import json
import math
import random
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image, ImageDraw

BASE_DIR = Path(__file__).resolve().parents[1]
BACKEND_DATA = BASE_DIR / "backend" / "data"
KEY_FILE = BACKEND_DATA / "seed_device_keys.json"

CST_OFFSET = "+08:00"


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def load_device_key(explicit: str | None, device_id: str) -> str:
    if explicit:
        return explicit
    if KEY_FILE.exists():
        data = json.loads(KEY_FILE.read_text(encoding="utf-8"))
        if device_id in data:
            return data[device_id]
    print(f"[错误] 找不到 {device_id} 的密钥。请先运行 backend/scripts/seed.py --reset", file=sys.stderr)
    raise SystemExit(1)


def make_synthetic_frame(width=1280, height=720, tick=0) -> bytes:
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        ratio = y / height
        draw.line(
            [(0, y), (width, y)],
            fill=(int(26 + 50 * ratio), int(88 + 60 * ratio), int(40 + 26 * ratio)),
        )
    # 一个缓慢移动的矩形，模拟"画面里有东西"，让叠框位置每次不同
    cx = 200 + (tick * 37) % (width - 400)
    cy = 240 + (tick * 23) % (height - 400)
    draw.rectangle([cx, cy, cx + 260, cy + 220], fill=(120, 160, 90))
    draw.text((40, 36), f"AgriSense synthetic {now_iso()}", fill=(235, 245, 235))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue()


def load_frame_from_dir(directory: Path) -> bytes:
    files = sorted(p for p in directory.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not files:
        raise SystemExit(f"[错误] 目录里没有图片: {directory}")
    return random.choice(files).read_bytes()


def grab_camera_frame() -> bytes:
    try:
        import cv2
    except ImportError as exc:
        raise SystemExit("[错误] 需要 opencv-python 才能用 --source camera") from exc
    cap = cv2.VideoCapture(0)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit("[错误] 摄像头读取失败")
    ok, buf = cv2.imencode(".jpg", frame)
    return buf.tobytes()


def build_telemetry(tick: int, inject: str) -> dict:
    hour = datetime.now().hour + datetime.now().minute / 60
    phase = math.sin(2 * math.pi * (hour - 9) / 24)
    temp = 22.0 + 6.0 * phase + random.gauss(0, 0.35)
    humidity = 66.0 - 9.0 * phase + random.gauss(0, 1.2)
    soil = 38.0 + random.gauss(0, 0.8)
    light = max(0.0, 40000 * math.sin(math.pi * (hour - 6) / 12)) if 6 <= hour <= 18 else 0.0

    if inject == "anomaly" and tick % 5 == 0:
        # 越界值：触发告警规则"温度 > 40"
        temp = 44.0 + random.uniform(0, 3)

    return {
        "temp": round(temp, 1),
        "humidity": round(max(0.0, min(100.0, humidity)), 1),
        "soil_moisture": round(max(0.0, min(100.0, soil)), 1),
        "light": round(light + random.gauss(0, 500), 1) if light > 0 else 0.0,
        "soil_ec": round(random.uniform(700, 1100), 0),
        "soil_ph": round(random.uniform(5.9, 7.1), 2),
    }


def build_meta(
    device_id: str, plot_id: int, tele: dict, msg_id: str, fw: str, loc: dict | None = None
) -> dict:
    """槽位全量快照：软件侧靠它与上次快照比对来识别插拔。

    loc 是可选的位置字段（lat/lng/fix_at/accuracy，见 FR-041）。
    没有 GPS 的模拟场景不传，服务端就当没报位置，与老固件行为一致。
    """
    meta = {
        "device_id": device_id,
        "plot_id": plot_id,
        "client_msg_id": msg_id,
        "captured_at": now_iso(),
        "fw_version": fw,
        "slots": [
            {
                "slot_no": 1,
                "module_type": "ENV_TH",
                "module_sn": "TH-0001",
                "status": "ok",
                "metrics": {"temp": tele["temp"], "humidity": tele["humidity"]},
            },
            {
                "slot_no": 2,
                "module_type": "SOIL",
                "module_sn": "SL-0007",
                "status": "ok",
                "metrics": {
                    "soil_moisture": tele["soil_moisture"],
                    "soil_ec": tele["soil_ec"],
                    "soil_ph": tele["soil_ph"],
                },
            },
            {
                "slot_no": 3,
                "module_type": "LIGHT",
                "module_sn": "LT-0012",
                "status": "ok",
                "metrics": {"light": tele["light"]},
            },
            {
                "slot_no": 4,
                "module_type": "CAM",
                "module_sn": "CM-0003",
                "status": "ok",
                "metrics": {},
            },
        ],
    }
    if loc:
        meta.update(loc)
    return meta


def send(session: requests.Session, base: str, key: str, meta: dict, image: bytes | None) -> tuple[bool, str]:
    try:
        resp = session.post(
            f"{base}/device/report",
            headers={"X-Device-Key": key},
            data={"meta": json.dumps(meta, ensure_ascii=False)},
            files={"image": ("frame.jpg", image, "image/jpeg")} if image else None,
            timeout=15,
        )
    except requests.RequestException as exc:
        return False, f"网络异常: {exc}"

    if resp.status_code in (200, 201):
        data = resp.json().get("data", {})
        flag = "重复" if data.get("duplicated") else "新增"
        events = data.get("slot_events") or []
        tail = f" 插拔事件{len(events)}条" if events else ""
        return True, f"{flag} record={data.get('record_id')}{tail}"
    return False, f"HTTP {resp.status_code}: {resp.text[:120]}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--device-id", default="DEV-001")
    parser.add_argument("--device-key", default=None)
    parser.add_argument("--plot-id", type=int, default=1)
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--source", choices=["synthetic", "images", "camera"], default="synthetic")
    parser.add_argument("--images-dir", default="")
    parser.add_argument("--inject", choices=["none", "anomaly"], default="none")
    parser.add_argument("--fail-first", type=int, default=0, help="前 N 次故意失败，验证断网补传")
    parser.add_argument("--rounds", type=int, default=0, help="上报次数，0 表示无限")
    # 可选 GPS：给了经纬度就在 meta 里带上位置（FR-041）。不给则行为与老固件一致。
    parser.add_argument("--lat", type=float, default=None, help="纬度（GCJ-02）")
    parser.add_argument("--lng", type=float, default=None, help="经度（GCJ-02）")
    parser.add_argument("--accuracy", type=float, default=8.0, help="定位精度（米）")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    key = load_device_key(args.device_key, args.device_id)
    session = requests.Session()
    pending: list[tuple[dict, bytes | None]] = []

    loc = None
    if args.lat is not None and args.lng is not None:
        loc = {"lat": args.lat, "lng": args.lng, "accuracy": args.accuracy}

    print(f"模拟采集端 -> {base}  设备={args.device_id} 周期={args.interval}s 源={args.source}")
    if loc:
        print(f"  携带位置：{loc['lat']:.5f}, {loc['lng']:.5f}（精度 {loc['accuracy']}m）")
    if args.inject == "anomaly":
        print("  已开启异常注入：每 5 次上报一个越界温度")

    tick = 0
    while True:
        tick += 1
        msg_id = f"SIM-{args.device_id}-{uuid.uuid4().hex[:12]}"

        if args.source == "images" and args.images_dir:
            image = load_frame_from_dir(Path(args.images_dir))
        elif args.source == "camera":
            image = grab_camera_frame()
        else:
            image = make_synthetic_frame(tick=tick)

        tele = build_telemetry(tick, args.inject)
        meta = build_meta(args.device_id, args.plot_id, tele, msg_id, "sim-1.0", loc)

        # 断网模拟：前 N 次只入队不发送
        if tick <= args.fail_first:
            pending.append((meta, image))
            print(f"[{tick:03d}] 模拟断网，已缓存（待补传 {len(pending)} 条）")
        else:
            if pending:
                print(f"      补传 {len(pending)} 条缓存 ...")
                while pending:
                    m, img = pending.pop(0)
                    ok, msg = send(session, base, key, m, img)
                    print(f"      补传 {m['client_msg_id']}: {msg}")
                    if not ok:
                        pending.insert(0, (m, img))
                        break

            ok, msg = send(session, base, key, meta, image)
            print(f"[{tick:03d}] {msg}")

        # 心跳：顺带拉取服务端下发的采集周期
        try:
            hb = session.post(
                f"{base}/device/heartbeat",
                headers={"X-Device-Key": key},
                json={"device_id": args.device_id, "fw_version": "sim-1.0"},
                timeout=5,
            )
            if hb.status_code == 200:
                cfg = hb.json()["data"]["config"]
                if cfg.get("interval_s") and abs(cfg["interval_s"] - args.interval) > 0.1:
                    print(f"      服务端下发周期 {cfg['interval_s']}s")
        except requests.RequestException:
            pass

        if args.rounds and tick >= args.rounds:
            print("已达指定轮次，退出")
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
