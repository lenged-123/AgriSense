"""统一业务错误码与异常。

设计约定见 API-AGRI-001 1.3：HTTP 状态码与业务 code 同时正确设置。
"""
from typing import Any


class AppError(Exception):
    """业务异常。抛出后由全局处理器转成统一响应包。"""

    def __init__(self, code: int, msg: str, http_status: int = 400) -> None:
        super().__init__(msg)
        self.code = code
        self.msg = msg
        self.http_status = http_status


class ErrorCode:
    OK = 0
    PARAM = 40001
    UNAUTHORIZED = 40101
    DEVICE_KEY_INVALID = 40102
    FORBIDDEN = 40301
    NOT_FOUND = 40401
    TOO_LARGE = 41301
    UNSUPPORTED_TYPE = 41501
    TOO_MANY = 42901
    INTERNAL = 50000


def raise_param(msg: str) -> None:
    raise AppError(ErrorCode.PARAM, msg, 400)


def raise_unauthorized(msg: str = "未登录或令牌失效") -> None:
    raise AppError(ErrorCode.UNAUTHORIZED, msg, 401)


def raise_forbidden(msg: str = "无权访问该数据") -> None:
    raise AppError(ErrorCode.FORBIDDEN, msg, 403)


def raise_not_found(msg: str = "资源不存在") -> None:
    raise AppError(ErrorCode.NOT_FOUND, msg, 404)


def ok(data: Any = None, msg: str = "ok") -> dict[str, Any]:
    """成功响应包。"""
    return {"code": ErrorCode.OK, "msg": msg, "data": data}
