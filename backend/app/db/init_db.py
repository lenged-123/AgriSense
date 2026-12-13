"""建表与结构兼容处理。

SQLAlchemy 的 create_all 只会创建缺失的表，**不会给已存在的表加列**。
开发期直接删库重建当然可以，但会丢历史数据。这里对已知的增量列做 ALTER TABLE 补齐，
保证老数据库升级到新版本代码时不会因为缺列而崩。
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

import app.models  # noqa: F401  触发全部实体注册
from app.db.base import Base
from app.db.session import engine

logger = logging.getLogger(__name__)

# (表名, 列名, 列定义) —— 仅登记可空列，避免 ALTER 时受 SQLite 默认值限制
_ADDITIVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("sensor_reading", "extra", "TEXT"),
    ("detection_result", "reviewed_label", "TEXT"),
    # V1.1 区域监控地图（FR-039~FR-045）：地块地理信息
    ("plot", "geo_type", "TEXT"),
    ("plot", "center_lat", "REAL"),
    ("plot", "center_lng", "REAL"),
    ("plot", "boundary_json", "TEXT"),
    ("plot", "geo_updated_at", "TEXT"),
    ("plot", "geo_source", "TEXT"),
    # V1.1 设备最新位置（只覆盖写，不保留轨迹）
    ("device", "last_lat", "REAL"),
    ("device", "location", "JSON"),
    ("device", "last_lng", "REAL"),
    ("device", "last_fix_at", "TEXT"),
    ("device", "loc_source", "TEXT"),
    ("device", "loc_accuracy", "REAL"),
)


def create_all(bind: Engine | None = None) -> None:
    target = bind or engine
    Base.metadata.create_all(bind=target)
    _ensure_columns(target)


def _ensure_columns(bind: Engine) -> None:
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table, column, ddl in _ADDITIVE_COLUMNS:
        if table not in existing_tables:
            continue
        columns = {col["name"] for col in inspector.get_columns(table)}
        if column in columns:
            continue
        with bind.begin() as conn:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        logger.info("结构升级：%s 新增列 %s", table, column)


if __name__ == "__main__":
    create_all()
    print("建表完成，共", len(Base.metadata.tables), "张表：")
    for name in sorted(Base.metadata.tables):
        print(" -", name)
