"""识别调度：调用独立推理服务，写入检测结果。

失败策略：重试 settings.infer_retry 次后置 failed，不阻塞采集链路。
原始采集记录与图片不受影响，定时补偿任务可再次拾取 pending 记录。
"""
import logging
import time
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import and_, or_

from app.core.config import settings
from app.core.timeutil import now, to_iso
from app.db.session import SessionLocal
from app.models.detection import DetectionObject, DetectionResult
from app.models.reading import MediaFile

logger = logging.getLogger(__name__)

# pending 超过这个时长仍未完成，视为任务丢失（进程重启等），需要补偿
STALE_PENDING_MINUTES = 5


def call_infer(image_path: Path) -> dict:
    """POST 到推理服务。返回 {"model_version": str, "objects": [...]}"""
    url = f"{settings.infer_base_url.rstrip('/')}/infer"
    with httpx.Client(timeout=settings.infer_timeout) as client:
        with image_path.open("rb") as fh:
            resp = client.post(
                url,
                files={"file": (image_path.name, fh, "image/jpeg")},
            )
        resp.raise_for_status()
        payload = resp.json()

    if "objects" not in payload:
        raise ValueError("推理服务返回缺少 objects 字段")
    return payload


def run_detection(media_id: int) -> None:
    """后台任务入口。必须用独立 session —— 请求的 session 在响应后已关闭。"""
    db = SessionLocal()
    try:
        media = db.get(MediaFile, media_id)
        if media is None:
            logger.warning("识别跳过：media %s 不存在", media_id)
            return

        result = (
            db.query(DetectionResult)
            .filter(DetectionResult.media_id == media_id)
            .first()
        )
        if result is None:
            result = DetectionResult(media_id=media_id, status="pending")
            db.add(result)
            db.flush()

        # 已完成的不要重复识别（后台任务可能被重复投递）
        if result.status in ("done", "reviewed"):
            return

        image_path = settings.media_path / media.rel_path
        if not image_path.exists():
            result.status = "failed"
            result.error_msg = "图片文件缺失"
            db.commit()
            return

        last_error = ""
        delay = 2.0
        for attempt in range(1, settings.infer_retry + 1):
            try:
                payload = call_infer(image_path)
                _apply_result(db, result, payload)
                db.commit()
                return
            except Exception as exc:  # noqa: BLE001  推理失败不应影响采集
                last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("识别失败 media=%s 第 %s 次: %s", media_id, attempt, last_error)
                if attempt < settings.infer_retry:
                    time.sleep(delay)
                    delay *= 3

        result.status = "failed"
        result.error_msg = last_error[:500]
        db.commit()

    except Exception:  # noqa: BLE001
        logger.exception("识别任务异常 media=%s", media_id)
        db.rollback()
    finally:
        db.close()


def retry_pending(limit: int = 20) -> int:
    """补偿扫描：重试 failed 的、以及卡在 pending 超过 5 分钟的记录。

    为什么需要它：推理服务是独立进程，重启期间的上报会被置 failed；
    没有这个扫描，这些记录会永久丢失识别结果，前端一直显示"识别中"。
    run_detection 内部对 done / reviewed 有短路，重复调用是安全的。
    """
    db = SessionLocal()
    try:
        cutoff = to_iso(now() - timedelta(minutes=STALE_PENDING_MINUTES))
        rows = (
            db.query(DetectionResult)
            .filter(
                or_(
                    DetectionResult.status == "failed",
                    and_(
                        DetectionResult.status == "pending",
                        DetectionResult.created_at < cutoff,
                    ),
                )
            )
            .order_by(DetectionResult.id)
            .limit(limit)
            .all()
        )
        media_ids = [row.media_id for row in rows]
    finally:
        db.close()

    for media_id in media_ids:
        run_detection(media_id)

    if media_ids:
        logger.info("识别补偿：重试 %s 条，前几条 media_id=%s", len(media_ids), media_ids[:5])
    return len(media_ids)


def _apply_result(db, result: DetectionResult, payload: dict) -> None:
    objects = payload.get("objects") or []
    # 重跑时先清掉旧目标，避免累加
    for old in list(result.objects):
        db.delete(old)
    db.flush()

    best: dict | None = None
    for item in objects:
        confidence = float(item.get("confidence", 0.0))
        bbox = item.get("bbox") or [0.0, 0.0, 0.0, 0.0]
        obj = DetectionObject(
            result_id=result.id,
            label=str(item.get("label", "unknown")),
            label_cn=item.get("label_cn"),
            confidence=confidence,
            bbox_x=float(bbox[0]),
            bbox_y=float(bbox[1]),
            bbox_w=float(bbox[2]),
            bbox_h=float(bbox[3]),
        )
        db.add(obj)
        if best is None or confidence > best["confidence"]:
            best = {"label": obj.label, "label_cn": obj.label_cn, "confidence": confidence}

    result.model_version = payload.get("model_version")
    result.status = "done"
    result.error_msg = None
    if best is not None:
        result.top_label = best["label"]
        result.top_conf = best["confidence"]
        result.need_review = 1 if best["confidence"] < settings.conf_threshold else 0
    else:
        result.top_label = None
        result.top_conf = None
        result.need_review = 0
