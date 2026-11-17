"""温湿度模块驱动。"""
from app.hardware.base import ModuleDriver


class EnvTHDriver(ModuleDriver):
    type_code = "ENV_TH"
    name = "温湿度模块"
    category = "sensor"
    protocol = "i2c"
    driver_key = "driver.env_th.v1"
    description = "SHT3x / DHT22 类数字温湿度模块，I2C 接口，3.3V 供电"
    metrics_schema = [
        {"key": "temp", "name": "温度", "unit": "℃", "min": -40, "max": 80},
        {"key": "humidity", "name": "湿度", "unit": "%RH", "min": 0, "max": 100},
    ]
