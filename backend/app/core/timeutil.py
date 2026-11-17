"""统一时间处理。

DB 设计约定：全库时间以 ISO8601 带时区字符串存储（见 DB-AGRI-001 1.2）。
理由是 SQLite 无原生时间类型，TEXT 存 ISO8601 可直接字符串比较排序，且时区不丢失。
所有跨模块的时间转换都必须走这里，不允许各处自己写 datetime.now()。
"""
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))


def now() -> datetime:
    """当前时间（带 +08:00 时区）。"""
    return datetime.now(CST)


def now_iso() -> str:
    return to_iso(now())


def to_iso(dt: datetime) -> str:
    """转 ISO8601 字符串；naive 时间按东八区解释。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt.isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    """解析 ISO8601；支持 Z 结尾；naive 时间按东八区解释。"""
    if not isinstance(value, str):
        raise TypeError(f"时间必须是字符串，收到 {type(value).__name__}")
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CST)
    return dt


def iso_valid(value: str) -> bool:
    """用于入参校验，不抛异常。"""
    try:
        parse_iso(value)
        return True
    except (ValueError, TypeError, AttributeError):
        return False
