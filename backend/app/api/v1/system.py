"""系统接口：健康检查、运维任务手动触发。"""
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.deps import DbSession, require_roles
from app.core.config import settings
from app.core.errors import ok
from app.core.timeutil import now_iso
from app.models.user import User
from app.services import detect_service, retention_service

router = APIRouter(tags=["system"])

AdminUser = Annotated[User, Depends(require_roles("admin"))]


def _probe_infer() -> str:
    try:
        resp = httpx.get(f"{settings.infer_base_url}/healthz", timeout=1.5)
        return "ok" if resp.status_code < 400 else "error"
    except Exception:  # noqa: BLE001  推理服务不可达不属于本服务故障
        return "down"


@router.get("/healthz")
def healthz(db: DbSession) -> dict:
    """存活检查。

    即使推理服务不可用也返回 HTTP 200，只用 status 字段区分：
    这样监控能分辨"服务挂了"（连不上）与"依赖挂了"（degraded）。
    """
    db_status = "ok"
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_status = "error"

    infer_status = _probe_infer()
    overall = "ok" if db_status == "ok" and infer_status == "ok" else "degraded"

    return ok(
        {
            "status": overall,
            "db": db_status,
            "infer": infer_status,
            "version": settings.version,
            "server_time": now_iso(),
        }
    )


@router.post("/system/retry-detection")
def retry_detection(operator: AdminUser) -> dict:
    """手动触发识别补偿。后台每 5 分钟也会自动跑一次，这个接口用于演示与排障。"""
    retried = detect_service.retry_pending(limit=50)
    return ok({"retried": retried})


@router.post("/system/retention")
def run_retention(
    operator: AdminUser,
    apply_archive: bool = Query(default=False, description="true 才真正移动超期图片"),
) -> dict:
    """手动触发数据清理。

    孤儿文件与失效缩略图会立即清理（零风险）；超期图片默认只统计不移动，
    传 apply_archive=true 才执行归档。
    """
    orphans = retention_service.purge_orphans(dry_run=False)
    archive = retention_service.archive_old_media(dry_run=not apply_archive)
    return ok({"orphans": orphans, "archive": archive})
