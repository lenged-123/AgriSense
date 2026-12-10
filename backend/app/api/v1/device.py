"""设备接入接口。"""
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, File, Form, Response, UploadFile

from app.api.deps import CurrentDevice, DbSession
from app.core.errors import ok
from app.schemas.device import HeartbeatIn
from app.services import detect_service, ingest_service

router = APIRouter(prefix="/device", tags=["device"])


@router.post("/report")
def report(
    device: CurrentDevice,
    db: DbSession,
    background: BackgroundTasks,
    response: Response,
    meta: Annotated[str, Form()],
    image: Annotated[UploadFile | None, File()] = None,
) -> dict:
    """数据上报。

    先落库后识别：本接口返回时识别尚未开始，识别结果需另行查询。
    状态码：新建 201，幂等命中 200。
    """
    result = ingest_service.handle_report(db, device, meta, image)

    if not result["duplicated"] and result.get("media_id"):
        background.add_task(detect_service.run_detection, result["media_id"])

    response.status_code = 200 if result["duplicated"] else 201
    return ok(result)


@router.post("/heartbeat")
def heartbeat(payload: HeartbeatIn, device: CurrentDevice, db: DbSession) -> dict:
    """心跳。顺带下发采集周期配置，并接收板端运行指标（CPU 温度/负载/内存等）。

    可选携带位置（lat/lng/accuracy）：板端只有这一条通道，
    位置随心跳上报是最省事的做法，服务端写库与上报通道共用同一套校验。
    """
    return ok(
        ingest_service.handle_heartbeat(
            db,
            device,
            payload.device_id,
            payload.fw_version,
            payload.system,
            lat=payload.lat,
            lng=payload.lng,
            fix_at=payload.fix_at,
            accuracy=payload.accuracy,
        )
    )
