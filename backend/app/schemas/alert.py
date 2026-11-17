"""告警出入参。"""
from typing import Literal

from pydantic import BaseModel, Field


class AlertPatchIn(BaseModel):
    status: Literal["acked", "resolved", "dismissed"] = Field(description="目标状态")
    handle_note: str | None = Field(default=None, max_length=500)
