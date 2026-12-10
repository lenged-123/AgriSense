"""设备上报与心跳的出入参。"""
from pydantic import BaseModel, Field, field_validator

from app.core.timeutil import iso_valid
from app.schemas.hardware import SlotSnapshot


class Telemetry(BaseModel):
    temp: float | None = None
    humidity: float | None = None
    soil_moisture: float | None = None
    light: float | None = None


class ReportMeta(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    plot_id: int = Field(ge=1)
    client_msg_id: str = Field(min_length=1, max_length=64)
    captured_at: str
    telemetry: Telemetry | None = None
    fw_version: str | None = None
    # 模块化：槽位全量快照。给出时以各槽位的 metrics 为准，
    # telemetry 作为兼容旧固件的方式保留。
    slots: list[SlotSnapshot] | None = None

    # 设备最新位置（FR-041）。全部可选：没装 GPS 的板子照旧上报，不受影响。
    # 这里**不加 ge/le**：越界坐标要「丢弃位置、保留遥测」，
    # 加 Pydantic 范围约束会返回 422 把整条上报打回去，正好违反需求。
    lat: float | None = None
    lng: float | None = None
    fix_at: str | None = None
    accuracy: float | None = None

    @field_validator("device_id", "client_msg_id")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("不能为空")
        return v

    @field_validator("captured_at")
    @classmethod
    def _iso(cls, v: str) -> str:
        if not iso_valid(v):
            raise ValueError("必须是 ISO8601 格式，如 2026-11-06T19:20:00+08:00")
        return v


class SystemInfo(BaseModel):
    """开发板运行状态快照。"""

    cpu_temp: float | None = Field(default=None, ge=-50, le=200, description="CPU 温度 ℃")
    cpu_load_1m: float | None = Field(default=None, ge=0, le=1000, description="1 分钟平均负载")
    mem_used_pct: float | None = Field(default=None, ge=0, le=100, description="内存占用 %")
    disk_used_pct: float | None = Field(default=None, ge=0, le=100, description="磁盘占用 %")
    uptime_s: int | None = Field(default=None, ge=0, description="开机时长（秒）")
    board_model: str | None = Field(default=None, max_length=64)
    os_version: str | None = Field(default=None, max_length=128)


class HeartbeatIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    fw_version: str | None = None
    # 板端自报的运行指标。字段全部可选——采不到的不报，前端就不显示，
    # 不要求板子必须实现全部采集项。
    system: SystemInfo | None = None
    # 位置也可随心跳上报：板端 agent 只有心跳一条通道，
    # 若只支持 /device/report，没装摄像头的板子就永远报不出位置。
    # 两条通道写同一组字段、同一套校验，不会互相覆盖出错。
    lat: float | None = None
    lng: float | None = None
    fix_at: str | None = None
    accuracy: float | None = None
