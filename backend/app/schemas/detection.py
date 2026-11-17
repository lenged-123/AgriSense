"""识别结果出入参。"""
from pydantic import BaseModel, Field


class DetectionReviewIn(BaseModel):
    """人工复核。

    复核结论写入 reviewed_label，原始 top_label 保持不变 ——
    两者分开存才能事后评估模型准确率。
    """

    reviewed_label: str = Field(min_length=1, max_length=64, description="人工判定的类别")
    note: str | None = Field(default=None, max_length=200)
