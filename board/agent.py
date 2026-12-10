#!/usr/bin/env python3
"""AgriSense 板端状态采集与上报。

设计约束：**只用 Python 标准库**。开发板上装 requests 要联网装包，
而标准库 urllib 足够完成一次 POST，少一个失败点。

采集项（采不到就跳过，不编造）：
    CPU 温度   /sys/class/thermal/thermal_zone*/temp（毫摄氏度）
    1 分钟负载  os.getloadavg()
    内存占用   /proc/meminfo
    磁盘占用   os.statvfs("/")
    开机时长   /proc/uptime
    板型       /proc/device-tree/model
    系统版本   platform

用法（在开发板上）：
    python3 agent.py --base http://192.168.137.1:8000/api/v1 \
                     --device-id DEV-001 \
                     --key <从 seed_device_keys.json 取的密钥> \
                     --interval 30

    # 后台常驻
    nohup python3 agent.py --key xxx > /var/log/agrisense-agent.log 2>&1 &

    # 开机自启（systemd）
    # 见 DEPLOY.md 第 9 章
"""
import argparse
import json
import os
import platform
import socket
import sys
import time
import urllib.error
import urllib.request


# ---------------- 采集 ----------------

def read_first(paths):
    for path in paths:
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            continue
    return None


def cpu_temp():
    """返回摄氏度。thermal_zone 的值是毫摄氏度。"""
    try:
        from glob import glob
        for path in sorted(glob("/sys/class/thermal/thermal_zone*/temp")):
            try:
                with open(path) as fh:
                    raw = fh.read().strip()
                if raw:
                    value = int(raw) / 1000.0
                    if -40 < value < 200:      # 明显异常的读数直接丢弃
                        return round(value, 1)
            except (OSError, ValueError):
                continue
    except Exception:
        pass
    return None


def cpu_load_1m():
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


def mem_used_pct():
    try:
        info = {}
        with open("/proc/meminfo") as fh:
            for line in fh:
                parts = line.split(":")
                if len(parts) == 2:
                    info[parts[0]] = int(parts[1].split()[0])
        total = info.get("MemTotal")
        if not total:
            return None
        available = info.get("MemAvailable", info.get("MemFree", 0))
        return round((total - available) / total * 100, 1)
    except (OSError, ValueError, KeyError):
        return None


def disk_used_pct(path="/"):
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        if not total:
            return None
        free = st.f_bfree * st.f_frsize
        return round((total - free) / total * 100, 1)
    except (AttributeError, OSError):
        return None


def uptime_s():
    try:
        with open("/proc/uptime") as fh:
            return int(float(fh.read().split()[0]))
    except (OSError, ValueError):
        return None


def board_model():
    raw = read_first([
        "/proc/device-tree/model",
        "/sys/firmware/devicetree/base/model",
    ])
    if raw:
        return raw.decode("utf-8", "ignore").strip("\x00").strip()[:64]
    return platform.machine()[:64] or None


def os_version():
    return f"{platform.system()} {platform.release()}"[:128]


def collect(device_id, loc=None):
    payload = {
        "device_id": device_id,
        "fw_version": "agent-1.0",
        "system": {
            "cpu_temp": cpu_temp(),
            "cpu_load_1m": cpu_load_1m(),
            "mem_used_pct": mem_used_pct(),
            "disk_used_pct": disk_used_pct(),
            "uptime_s": uptime_s(),
            "board_model": board_model(),
            "os_version": os_version(),
        },
    }
    # 全空的 system 没有意义，宁可不发
    if all(v is None for v in payload["system"].values()):
        payload.pop("system")
    # 位置可选：板子没接 GPS 模块时不带这两个字段，服务端保留上次位置不变
    if loc:
        payload.update(loc)
    return payload


# ---------------- 上报 ----------------

def post(url, key, payload, timeout=8):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Device-Key": key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")[:160]
        return False, f"HTTP {exc.code}: {body}"
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        return False, f"网络异常: {exc}"
    except ValueError as exc:
        return False, f"响应解析失败: {exc}"


def main():
    parser = argparse.ArgumentParser(description="AgriSense 板端状态上报")
    parser.add_argument("--base", default="http://192.168.137.1:8000/api/v1",
                        help="服务端地址，必须是开发板能访问到的 IP")
    parser.add_argument("--device-id", default="DEV-001")
    parser.add_argument("--key", required=True, help="设备密钥 X-Device-Key")
    parser.add_argument("--interval", type=float, default=30.0)
    parser.add_argument("--once", action="store_true", help="只报一次，用于连通性测试")
    # 可选位置：接了 GPS 模块（如 ATGM336H，串口输出 NMEA）时填实测经纬度。
    # 没接就不传，服务端不会覆盖已有位置，也不会因为缺位置而拒绝心跳。
    parser.add_argument("--lat", type=float, default=None, help="纬度（GCJ-02 或 WGS-84 近似）")
    parser.add_argument("--lng", type=float, default=None, help="经度")
    parser.add_argument("--accuracy", type=float, default=10.0, help="定位精度（米）")
    args = parser.parse_args()

    url = args.base.rstrip("/") + "/device/heartbeat"
    loc = None
    if args.lat is not None and args.lng is not None:
        loc = {"lat": args.lat, "lng": args.lng, "accuracy": args.accuracy}

    print(f"[agent] {args.device_id} -> {url}  周期 {args.interval}s")
    print(f"[agent] 板型 {board_model()}  系统 {os_version()}")
    if loc:
        print(f"[agent] 携带位置 {loc['lat']:.5f}, {loc['lng']:.5f}")

    failures = 0
    while True:
        payload = collect(args.device_id, loc)
        ok, result = post(url, args.key, payload)

        if ok:
            if failures:
                print(f"[agent] 已恢复连接（此前连续失败 {failures} 次）")
                failures = 0
            sysinfo = payload.get("system", {})
            print(
                "[agent] 上报成功 "
                f"温度={sysinfo.get('cpu_temp')} "
                f"负载={sysinfo.get('cpu_load_1m')} "
                f"内存={sysinfo.get('mem_used_pct')}% "
                f"磁盘={sysinfo.get('disk_used_pct')}%"
            )
        else:
            failures += 1
            print(f"[agent] 上报失败（连续 {failures} 次）: {result}")

        if args.once:
            sys.exit(0 if ok else 1)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
