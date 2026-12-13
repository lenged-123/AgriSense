"""设备选点和监测边界使用腾讯地图 GCJ-02 经纬度。"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-85, le=85)


def _cross(a, b, c):
    return (b[0]-a[0]) * (c[1]-a[1]) - (b[1]-a[1]) * (c[0]-a[0])


def _intersects(a, b, c, d):
    for i in (0, 1):
        if max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]):
            return False
    return (_cross(a, b, c) * _cross(a, b, d) <= 0
            and _cross(c, d, a) * _cross(c, d, b) <= 0)


class DeviceLocation(Point):
    mode: Literal["point", "circle", "polygon"]
    radius_m: float | None = Field(default=None, ge=1, le=100000)
    vertices: list[Point] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def check_shape(self):
        if (self.mode == "circle") != (self.radius_m is not None):
            raise ValueError("圆形范围需要半径，其他模式不接受半径")
        if self.mode != "polygon":
            if self.vertices:
                raise ValueError("仅多边形模式接受边界点")
            return self

        # 整数微度与前端精度一致，避免浮点误差影响共线判断。
        points = [(round(p.lng * 1e6), round(p.lat * 1e6)) for p in self.vertices]
        if len(points) < 3 or len(set(points)) != len(points):
            raise ValueError("边界至少需要三个点，且不能重复")
        edges = list(zip(points, points[1:] + points[:1]))
        for i, (a, b) in enumerate(edges):
            prev = points[i-1]
            if _cross(prev, a, b) == 0 and _intersects(prev, a, b, b):
                raise ValueError("边界不能折返重叠")
            for j in range(i + 2, len(edges)):
                if i == 0 and j == len(edges) - 1:
                    continue  # 首尾相邻
                if _intersects(a, b, *edges[j]):
                    raise ValueError("监测范围的边界不能交叉")
        if sum(a[0]*b[1] - a[1]*b[0] for a, b in edges) == 0:
            raise ValueError("监测范围面积不能为零")
        return self
