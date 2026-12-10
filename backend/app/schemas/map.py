"""区域监控地图的出入参（FR-039~FR-045）。

坐标系统一 GCJ-02。这里**只做类型校验，不做范围校验**：
范围判定放在 map_service，因为两类接口对越界的处理不同——
边界越界要返回 400 并说明原因，设备位置越界只丢弃位置、
不能影响遥测入库（SRS FR-041 异常处理）。
如果在这里用 Field(ge=..., le=...) 拦住，FastAPI 会直接返回 422
且响应体不走 {code,msg,data} 统一包，两处都不符合需求。
"""
from pydantic import BaseModel


class GeoPoint(BaseModel):
    lat: float
    lng: float


class BoundaryIn(BaseModel):
    """保存地块边界。

    boundary 为 3~200 个顶点（数量与自相交在 service 里校），
    顺时针存储、不重复首点。center 省略时由顶点重心计算。
    """

    boundary: list[GeoPoint]
    center: GeoPoint | None = None


class DeviceLocationIn(BaseModel):
    """管理员手工修正设备位置（FR-041 的 gps 之外的第二来源）。"""

    lat: float
    lng: float
    accuracy: float | None = None
