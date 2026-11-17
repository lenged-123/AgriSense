"""用户实体。"""
from sqlalchemy import CheckConstraint, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import now_iso
from app.db.base import Base

ROLES = ("farmer", "agronomist", "admin")


class User(Base):
    __tablename__ = "user"
    __table_args__ = (
        CheckConstraint("role IN ('farmer','agronomist','admin')", name="ck_user_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_login_at: Mapped[str | None] = mapped_column(Text)
    # 时间用 Python 端生成而非 server_default：SQLite 的 CURRENT_TIMESTAMP 返回 UTC，
    # 与本项目统一的 +08:00 约定不符
    created_at: Mapped[str] = mapped_column(Text, nullable=False, default=now_iso)

    @property
    def is_active(self) -> bool:
        return self.status == 1
