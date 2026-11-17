"""端到端冒烟测试：一条命令验完整闭环。

覆盖 API-AGRI-001 第 7.2 节约定的 8 步，任一失败即退出并打印响应体。

前置：
    python scripts/seed.py --reset
    uvicorn app.main:app --port 8000     （另开一个窗口）

用法：
    python scripts/smoke_test.py
    python scripts/smoke_test.py --base http://127.0.0.1:8000/api/v1
"""
import argparse
import io
import json
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import requests  # noqa: E402
from PIL import Image  # noqa: E402

from app.core.config import DATA_DIR  # noqa: E402

PASSED: list[str] = []
RUN_ID = str(int(time.time()))


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(label)
        print(f"  [PASS] {label}")
    else:
        print(f"  [FAIL] {label}  {detail}")
        raise SystemExit(1)


def make_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (40, 130, 70)).save(buf, format="JPEG")
    return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    session = requests.Session()

    print(f"冒烟测试 -> {base}")

    # 1 健康检查
    r = session.get(f"{base}/healthz", timeout=10)
    check("healthz 可达", r.status_code == 200, r.text)
    health = r.json()["data"]
    check("数据库连接正常", health["db"] == "ok", str(health))
    print(f"       推理服务状态: {health['infer']}（down 不影响采集，属预期降级）")

    # 2 登录
    r = session.post(
        f"{base}/auth/login", json={"username": "farmer01", "password": "123456"}
    )
    check("登录成功", r.status_code == 200, r.text)
    body = r.json()
    check("返回统一响应包", set(body) == {"code", "msg", "data"}, str(body.keys()))
    token = body["data"]["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 3 当前用户
    r = session.get(f"{base}/auth/me", headers=headers)
    me = r.json()["data"]
    check("令牌有效", r.status_code == 200 and me["username"] == "farmer01", r.text)
    plot_ids = me["plot_ids"]
    check("农户有可见地块", len(plot_ids) > 0, str(plot_ids))

    # 4 设备上报
    key_file = DATA_DIR / "seed_device_keys.json"
    if not key_file.exists():
        print("  [FAIL] 未找到设备密钥，请先运行 seed.py --reset")
        raise SystemExit(1)
    keys = json.loads(key_file.read_text(encoding="utf-8"))
    device_key = keys["DEV-001"]

    meta = {
        "device_id": "DEV-001",
        "plot_id": plot_ids[0],
        # 每次运行用唯一 ID，保证脚本可重复执行；幂等性由下面的重复提交专门验证
        "client_msg_id": f"SMOKE-{RUN_ID}-001",
        "captured_at": "2026-11-06T20:00:00+08:00",
        "telemetry": {
            "temp": 25.3,
            "humidity": 60.1,
            "soil_moisture": 37.2,
            "light": 8000,
        },
        "fw_version": "smoke",
    }
    r = session.post(
        f"{base}/device/report",
        headers={"X-Device-Key": device_key},
        data={"meta": json.dumps(meta)},
        files={"image": ("smoke.jpg", make_jpeg(), "image/jpeg")},
    )
    check("上报成功（201）", r.status_code == 201, r.text)
    record_id = r.json()["data"]["record_id"]
    media_id = r.json()["data"]["media_id"]
    check("返回 record_id 与 media_id", bool(record_id) and bool(media_id), r.text)

    # 5 幂等
    r = session.post(
        f"{base}/device/report",
        headers={"X-Device-Key": device_key},
        data={"meta": json.dumps(meta)},
        files={"image": ("smoke.jpg", make_jpeg(), "image/jpeg")},
    )
    check("重复上报返回 200", r.status_code == 200, r.text)
    dup = r.json()["data"]
    check("幂等命中标记正确", dup["duplicated"] is True, str(dup))
    check("幂等返回同一记录", dup["record_id"] == record_id, str(dup))

    # 6 地块详情
    r = session.get(f"{base}/plots/{plot_ids[0]}", headers=headers)
    check("地块详情可查", r.status_code == 200, r.text)
    detail = r.json()["data"]
    check(
        "详情聚合字段齐全",
        all(k in detail for k in ("plot", "devices", "latest_reading", "latest_detection")),
        str(detail.keys()),
    )

    # 7 时序
    r = session.get(
        f"{base}/plots/{plot_ids[0]}/timeseries",
        headers=headers,
        params={
            "from": "2026-11-01T00:00:00+08:00",
            "to": "2026-11-07T00:00:00+08:00",
            "granularity": "hour",
        },
    )
    check("时序数据可查", r.status_code == 200, r.text)
    check("时序有数据点", len(r.json()["data"]["points"]) > 0, r.text[:200])

    # 8 图片文件
    r = session.get(f"{base}/media/{media_id}/file", headers=headers)
    check("图片可访问", r.status_code == 200 and len(r.content) > 100, str(r.status_code))
    r = session.get(f"{base}/media/{media_id}/file", headers=headers, params={"thumb": 1})
    check("缩略图可访问", r.status_code == 200, str(r.status_code))

    # 9 告警列表与处置
    r = session.get(f"{base}/alerts", headers=headers, params={"status": "pending"})
    check("告警列表可查", r.status_code == 200, r.text)
    alerts = r.json()["data"]["items"]
    if alerts:
        alert_id = alerts[0]["id"]
        r = session.patch(
            f"{base}/alerts/{alert_id}",
            headers=headers,
            json={"status": "acked", "handle_note": "冒烟测试确认"},
        )
        check("告警可确认", r.status_code == 200, r.text)
        check("告警状态已变更", r.json()["data"]["status"] == "acked", r.text)

    # 10 看板
    r = session.get(f"{base}/dashboard/overview", headers=headers)
    check("看板总览可查", r.status_code == 200, r.text)
    stat = r.json()["data"]["stat"]
    check("看板统计字段齐全", "plot_count" in stat and "device_total" in stat, str(stat))

    # 11 模块类型注册表
    r = session.get(f"{base}/module-types")
    check("模块类型注册表可查", r.status_code == 200, r.text)
    type_codes = {item["type_code"] for item in r.json()["data"]["items"]}
    check(
        "内置模块类型齐全",
        {"ENV_TH", "SOIL", "LIGHT", "CAM"} <= type_codes,
        str(type_codes),
    )

    # 12 带槽位快照上报（热插拔）
    slot_meta = {
        "device_id": "DEV-001",
        "plot_id": plot_ids[0],
        "client_msg_id": f"SMOKE-SLOT-{RUN_ID}",
        "captured_at": "2026-11-06T20:05:00+08:00",
        "slots": [
            {
                "slot_no": 1,
                "module_type": "ENV_TH",
                "module_sn": "TH-SMOKE",
                "status": "ok",
                "metrics": {"temp": 26.1, "humidity": 57.3},
            },
            {
                "slot_no": 2,
                "module_type": "SOIL",
                "module_sn": "SL-SMOKE",
                "status": "ok",
                "metrics": {"soil_moisture": 36.2, "soil_ec": 880, "soil_ph": 6.5},
            },
            {
                "slot_no": 5,
                "module_type": "CO2_NDIR",
                "module_sn": "CO-SMOKE",
                "status": "ok",
                "metrics": {"co2": 430},
            },
        ],
    }
    r = session.post(
        f"{base}/device/report",
        headers={"X-Device-Key": device_key},
        data={"meta": json.dumps(slot_meta)},
    )
    check("带槽位上报成功", r.status_code == 201, r.text)
    slot_events = r.json()["data"]["slot_events"]
    # 槽位无变化时不产生事件是正确行为，因此只断言字段存在；
    # 真的产生过插拔事件由下面的 /slot-events 流水验证
    check("返回 slot_events 字段", isinstance(slot_events, list), str(slot_events))

    # 13 槽位面板
    r = session.get(f"{base}/devices/DEV-001/slots", headers=headers)
    check("槽位状态可查", r.status_code == 200, r.text)
    slots = r.json()["data"]["slots"]
    check(
        "槽位带模块类型与驱动信息",
        any(s["module_type"] == "ENV_TH" and s["driver_known"] for s in slots),
        str(slots),
    )
    check(
        "未注册模块被标为未识别",
        any(s["status"] == "unknown" for s in slots),
        str([s["status"] for s in slots]),
    )

    # 14 设备列表
    r = session.get(f"{base}/devices", headers=headers)
    check("设备列表可查", r.status_code == 200, r.text)
    devices = r.json()["data"]["items"]
    check("设备列表含槽位统计", all("slot_count" in d for d in devices), str(devices[:1]))

    # 15 插拔事件流水
    r = session.get(f"{base}/slot-events", headers=headers)
    check("插拔事件流水可查", r.status_code == 200, r.text)
    check("事件流水非空", len(r.json()["data"]["items"]) > 0, r.text[:200])

    # 16 越权校验
    other = "P-B01"
    r = session.get(f"{base}/plots", headers=headers)
    codes = [p["code"] for p in r.json()["data"]["items"]]
    check("农户看不到他人地块", other not in codes, str(codes))

    print(f"\n全部通过：{len(PASSED)} 项检查")


if __name__ == "__main__":
    main()
