"""光照模块驱动。"""
from app.hardware.base import ModuleDriver


class LightDriver(ModuleDriver):
    type_code = "LIGHT"
    name = "光照模块"
    category = "sensor"
    protocol = "i2c"
    driver_key = "driver.light.v1"
    description = "BH1750 / TSL2591 类数字光照模块，I2C 接口"
    metrics_schema = [
        {"key": "light", "name": "光照强度", "unit": "lux", "min": 0, "max": 200000},
    ]
