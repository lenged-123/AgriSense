"""硬件模块化相关出入参。"""
from typing import Literal

from pydantic import BaseModel, Field


class SlotSnapshot(BaseModel):
    """一个槽位的当前状态。设备上报时按槽位逐条给出。"""

    slot_no: int = Field(ge=1, le=16, description="槽位编号 1~16")
    module_type: str | None = Field(default=None, max_length=32, description="模块类型码")
    module_sn: str | None = Field(default=None, max_length=64, description="模块序列号")
    status: Literal["ok", "empty", "error", "unknown"] = "ok"
    metrics: dict[str, float] | None = Field(default=None, description="该模块的读数")
    note: str | None = Field(default=None, max_length=200)


class ModuleTypeOut(BaseModel):
    type_code: str
    name: str
    category: str
    protocol: str
    driver_key: str
    description: str | None = None
    metrics_schema: list[dict] = Field(default_factory=list)
