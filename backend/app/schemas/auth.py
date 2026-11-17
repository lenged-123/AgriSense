"""认证相关出入参。"""
from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str | None = None
    role: str


class LoginOut(BaseModel):
    token: str
    expires_in: int
    user: UserOut


class MeOut(UserOut):
    plot_ids: list[int] = Field(default_factory=list)
    last_login_at: str | None = None


class ChangePasswordIn(BaseModel):
    """本人修改口令：必须验原口令，防止令牌被盗后直接改密。"""

    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=64)
