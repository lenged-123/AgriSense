"""应用入口：中间件、异常处理、路由装配。"""
import asyncio
import contextlib
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import (
    alerts,
    auth,
    dashboard,
    detections,
    device,
    hardware,
    map as map_api,
    media,
    plots,
    system,
    users,
)
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.init_db import create_all
from app.services import detect_service, retention_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
)
logger = logging.getLogger("agrisense")


async def _maintenance_loop() -> None:
    """后台维护任务。

    - 识别补偿：每 5 分钟扫一次 failed / 长时间 pending 的记录；
    - 数据清理：每 6 小时做一次零风险的孤儿文件清理。
    两者都在线程池里跑，避免阻塞事件循环。
    """
    await asyncio.sleep(30)  # 让服务先完成启动
    last_cleanup = 0.0
    while True:
        try:
            retried = await asyncio.to_thread(detect_service.retry_pending)
            if retried:
                logger.info("识别补偿：重试 %s 条", retried)
        except Exception:  # noqa: BLE001
            logger.exception("识别补偿失败")

        elapsed = asyncio.get_running_loop().time()
        if elapsed - last_cleanup > 6 * 3600:
            last_cleanup = elapsed
            try:
                info = await asyncio.to_thread(retention_service.run_daily)
                logger.info("数据清理：%s", info)
            except Exception:  # noqa: BLE001
                logger.exception("数据清理失败")

        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    create_all()
    task = asyncio.create_task(_maintenance_loop())
    logger.info("数据库就绪，环境=%s，版本=%s", settings.app_env, settings.version)
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    docs_url="/docs" if settings.is_dev else None,
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.is_dev else [],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """为每个请求生成 ID 并回写响应头，便于前后端对齐排查。"""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    # 前端静态文件必须每次校验新鲜度，否则改完页面用户看到的是缓存旧版，
    # 会误以为改动没生效（排查前端问题时这是最容易踩的坑）
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={"code": exc.code, "msg": exc.msg, "data": None},
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("未捕获异常 rid=%s %s", getattr(request.state, "request_id", "-"), exc)
    return JSONResponse(
        status_code=500,
        content={"code": ErrorCode.INTERNAL, "msg": "服务端内部错误", "data": None},
    )


app.include_router(system.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(device.router, prefix="/api/v1")
app.include_router(plots.router, prefix="/api/v1")
app.include_router(dashboard.router, prefix="/api/v1")
app.include_router(detections.router, prefix="/api/v1")
app.include_router(media.router, prefix="/api/v1")
app.include_router(alerts.router, prefix="/api/v1")
app.include_router(hardware.router, prefix="/api/v1")
app.include_router(map_api.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")

# ---------- 前端托管 ----------
# 前端为零构建的 Vue 全局构建版本，直接由后端托管，
# 演示时只需起一个进程，不用再开 5173。
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")
