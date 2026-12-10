"""区域监控地图接口（FR-039、FR-042~FR-045）。

只做参数接收与响应组装，几何与权限逻辑都在 map_service，
路由层不出现任何判定规则（SRS M-03 分层要求）。
"""
from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.core.errors import ok
from app.services import map_service

router = APIRouter(prefix="/map", tags=["map"])


@router.get("/overview")
def get_map_overview(user: CurrentUser, db: DbSession) -> dict:
    """地图页首屏聚合：可见地块边界、设备点位与状态、在线地图配置。

    叠加在现有 /plots 与 /devices 之上而不复用它们的响应：
    地图要的是「几何 + 状态」的轻量结构，列表页带的是分页与人读字段，
    强行复用会让两边互相牵制。
    """
    return ok(map_service.overview(db, user))
