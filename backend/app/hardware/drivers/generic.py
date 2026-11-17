"""兜底驱动：软件还不认识的模块。

不报错、不丢数据，把原始数值原样透传并标记为 unknown，
让运维能看见"这里插了个新东西"，再决定要不要补驱动。
"""
from app.hardware.base import ModuleDriver

_MAX_KEY_LEN = 32
_MAX_VALUE = 1e9


class GenericDriver(ModuleDriver):
    type_code = "GENERIC"
    name = "未识别模块"
    category = "sensor"
    protocol = "unknown"
    driver_key = "driver.generic.v1"
    description = "兜底驱动：不认识的模块类型，原样透传数值"
    metrics_schema: list[dict] = []

    def parse(self, raw: dict) -> dict[str, float]:
        values: dict[str, float] = {}
        for key, value in raw.items():
            if value is None or isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            # 防止脏数据把库撑爆
            if abs(number) > _MAX_VALUE:
                continue
            values[str(key)[:_MAX_KEY_LEN]] = number
        return values

    def validate(self, values: dict[str, float]) -> tuple[bool, str]:
        return True, ""
