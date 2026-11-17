"""内置驱动清单。

新增一种可插拔模块的标准动作：
1. 在本目录加一个 driver 文件，继承 ModuleDriver 并声明 type_code / metrics_schema；
2. 在下面的 _BUILTIN 元组里加一行；
3. 在 module_type 表（或 seed 脚本）登记同 type_code 的类型。
核心业务代码不需要任何改动。
"""
from app.hardware.base import ModuleDriver
from app.hardware.drivers.camera import CameraDriver
from app.hardware.drivers.env_th import EnvTHDriver
from app.hardware.drivers.generic import GenericDriver
from app.hardware.drivers.light import LightDriver
from app.hardware.drivers.soil import SoilDriver

_BUILTIN: tuple[type[ModuleDriver], ...] = (
    EnvTHDriver,
    SoilDriver,
    LightDriver,
    CameraDriver,
)

__all__ = [
    "CameraDriver",
    "EnvTHDriver",
    "GenericDriver",
    "LightDriver",
    "SoilDriver",
    "register_all",
]


def register_all(register_fn) -> None:  # noqa: ANN001
    """把内置驱动注册进 registry。registry 在导入时调用一次。"""
    for driver_cls in _BUILTIN:
        register_fn(driver_cls())
