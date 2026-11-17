"""驱动注册表。

registry 是"模块类型 -> 驱动实例"的唯一入口。
热插拔时拿不到驱动的模块不会报错，而是落到 GenericDriver（原样透传），
保证"插了一个软件还不认识的模块"时系统仍然能工作并留下记录。
"""
from app.hardware.base import ModuleDriver
from app.hardware.drivers import register_all

_registry: dict[str, ModuleDriver] = {}


def register(driver: ModuleDriver) -> ModuleDriver:
    _registry[driver.type_code] = driver
    return driver


def get(type_code: str | None) -> ModuleDriver:
    """返回驱动实例；未注册的类型返回 GenericDriver。"""
    from app.hardware.drivers.generic import GenericDriver

    if not type_code:
        return GenericDriver()
    return _registry.get(type_code, GenericDriver())


def is_known(type_code: str | None) -> bool:
    return bool(type_code) and type_code in _registry


def all_types() -> list[ModuleDriver]:
    return sorted(_registry.values(), key=lambda d: d.type_code)


def snapshot_schema() -> list[dict]:
    return [d.describe() for d in all_types()]


register_all(register)
