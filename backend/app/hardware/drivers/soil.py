"""土壤模块驱动。"""
from app.hardware.base import ModuleDriver


class SoilDriver(ModuleDriver):
    type_code = "SOIL"
    name = "土壤多参数模块"
    category = "sensor"
    protocol = "uart"
    driver_key = "driver.soil.v1"
    description = "土壤含水率 + 电导率，RS485/Modbus，12V 供电"
    metrics_schema = [
        {"key": "soil_moisture", "name": "土壤含水率", "unit": "%", "min": 0, "max": 100},
        {"key": "soil_ec", "name": "土壤电导率", "unit": "us/cm", "min": 0, "max": 20000},
        {"key": "soil_ph", "name": "土壤 pH", "unit": "pH", "min": 0, "max": 14},
    ]
