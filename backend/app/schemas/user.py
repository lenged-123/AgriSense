"""用户管理出入参。仅管理员可用。"""
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 用户名限定为字母/数字/下划线：避免中文、空格、@ 等在不同终端与日志里出现歧义
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")

RoleLiteral = Literal["farmer", "agronomist", "admin"]

PASSWORD_HINT = "口令至少 6 位，最多 64 位"


class UserCreateIn(BaseModel):
    username: str
    password: str = Field(min_length=6, max_length=64, description=PASSWORD_HINT)
    display_name: str | None = Field(default=None, max_length=32)
    role: RoleLiteral = "farmer"
    # 建号时可直接把某个地块划给该用户（用于农户）。地块已有归属时会转移。
    plot_id: int | None = Field(default=None, ge=1)

    @field_validator("username")
    @classmethod
    def _check_username(cls, v: str) -> str:
        v = (v or "").strip()
        if not USERNAME_RE.match(v):
            raise ValueError("用户名需 3~32 位，仅限字母、数字、下划线")
        return v

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if len(v.strip()) < 6:
            raise ValueError(PASSWORD_HINT)
        return v


class UserUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=32)
    role: RoleLiteral | None = None
    status: int | None = Field(default=None, ge=0, le=1, description="1 启用 0 停用")


class PasswordResetIn(BaseModel):
    new_password: str = Field(min_length=6, max_length=64, description=PASSWORD_HINT)

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if len(v.strip()) < 6:
            raise ValueError(PASSWORD_HINT)
        return v
