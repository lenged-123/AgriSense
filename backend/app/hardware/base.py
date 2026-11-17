"""模块驱动基类。

一个驱动 = 一种可插拔模块的"软件身份"。它只声明三件事：
1. 这个模块能测什么（metrics_schema）；
2. 原始读数怎么转成标准指标（parse）；
3. 值域是否合法（validate）。

驱动不碰数据库、不发请求，纯函数式，便于单测。
"""
from abc import ABC


class ModuleDriver(ABC):
    type_code: str = ""          # 与 module_type.type_code 对应
    name: str = ""
    category: str = "sensor"     # sensor / camera / actuator
    protocol: str = "i2c"        # i2c / uart / 1wire / gpio / usb / csi
    driver_key: str = ""
    description: str = ""
    # [{"key":"temp","name":"温度","unit":"℃","min":-40,"max":80}]
    metrics_schema: list[dict] = []

    def parse(self, raw: dict) -> dict[str, float]:
        """把模块原始读数转成标准指标。

        只接受 metrics_schema 里声明过的键，且只接受能转 float 的值。
        模块固件多发字段不会污染数据，类型错误也不会让整条上报失败。
        """
        values: dict[str, float] = {}
        for item in self.metrics_schema:
            key = item["key"]
            if key not in raw:
                continue
            value = raw[key]
            if value is None or isinstance(value, bool):
                continue
            try:
                values[key] = float(value)
            except (TypeError, ValueError):
                continue
        return values

    def validate(self, values: dict[str, float]) -> tuple[bool, str]:
        """量程校验。返回 (是否合法, 不合法原因)。"""
        for item in self.metrics_schema:
            key = item["key"]
            value = values.get(key)
            if value is None:
                continue
            low, high = item.get("min"), item.get("max")
            if low is not None and value < low:
                return False, f"{key}={value} 低于下限 {low}"
            if high is not None and value > high:
                return False, f"{key}={value} 高于上限 {high}"
        return True, ""

    def describe(self) -> dict:
        return {
            "type_code": self.type_code,
            "name": self.name,
            "category": self.category,
            "protocol": self.protocol,
            "driver_key": self.driver_key,
            "description": self.description,
            "metrics_schema": self.metrics_schema,
        }
