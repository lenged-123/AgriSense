"""YOLO 推理服务（独立进程，默认 8001）。

与业务后端的关系：只通过 HTTP 交互，不 import 任何业务代码。
这样做的三个好处（见 SAD 1.1）：
1. torch + ultralytics 约 2GB，业务后端不必背这个包袱；
2. 推理 OOM 或卡死不会拖垮业务进程；
3. 换更强模型 / 换机器只改一个地址。

启动：
    uvicorn ml.server:app --host 127.0.0.1 --port 8001

模型加载失败时服务仍然启动，healthz 报 degraded，/infer 返回空结果并附原因。
业务侧据此把记录置 failed，采集链路不受影响。
"""
import io
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, UploadFile
from PIL import Image

from ml.labels import to_cn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s [infer] %(message)s")
logger = logging.getLogger("infer")

MODEL_NAME = os.getenv("AGRI_INFER_MODEL", "yolo11n.pt")
CONF = float(os.getenv("AGRI_INFER_CONF", "0.25"))
MAX_OBJECTS = 30

_state: dict = {"model": None, "error": None, "version": MODEL_NAME}


def _load_model() -> None:
    try:
        from ultralytics import YOLO

        logger.info("加载模型 %s ...", MODEL_NAME)
        _state["model"] = YOLO(MODEL_NAME)
        _state["error"] = None
        logger.info("模型就绪")
    except Exception as exc:  # noqa: BLE001
        _state["model"] = None
        _state["error"] = f"{type(exc).__name__}: {exc}"
        logger.warning("模型加载失败，服务以降级模式运行: %s", _state["error"])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _load_model()
    yield


app = FastAPI(title="AgriSense 推理服务", version="1.0", lifespan=lifespan)


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok" if _state["model"] is not None else "degraded",
        "model": _state["version"],
        "loaded": _state["model"] is not None,
        "error": _state["error"],
    }


@app.post("/infer")
async def infer(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    try:
        image = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        return {"model_version": _state["version"], "objects": [], "error": f"图片解码失败: {exc}"}

    model = _state["model"]
    if model is None:
        return {
            "model_version": _state["version"],
            "objects": [],
            "error": _state["error"] or "模型未加载",
        }

    results = model.predict(image, verbose=False, conf=CONF)
    boxes = results[0].boxes if results else None
    objects: list[dict] = []
    if boxes is not None and len(boxes) > 0:
        names = results[0].names
        # xywhn = 归一化中心点坐标 (cx, cy, w, h)，转成左上角 (x, y, w, h)
        for xywhn, conf, cls_id in zip(
            boxes.xywhn.tolist(), boxes.conf.tolist(), boxes.cls.tolist()
        ):
            cx, cy, w, h = xywhn
            label = names[int(cls_id)]
            objects.append(
                {
                    "label": label,
                    "label_cn": to_cn(label),
                    "confidence": round(float(conf), 4),
                    "bbox": [
                        round(max(0.0, cx - w / 2), 4),
                        round(max(0.0, cy - h / 2), 4),
                        round(min(w, 1.0), 4),
                        round(min(h, 1.0), 4),
                    ],
                }
            )
        objects.sort(key=lambda o: o["confidence"], reverse=True)
        objects = objects[:MAX_OBJECTS]

    return {"model_version": _state["version"], "objects": objects}
