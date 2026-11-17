"""ORM 基类。所有实体继承 Base。"""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
