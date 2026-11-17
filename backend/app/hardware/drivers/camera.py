"""摄像头模块驱动。

摄像头不产生数值遥测，它产生图片。因此 metrics_schema 为空，
图片仍走原有的 image 上传通道，模块化只影响"身份识别"这一层。
"""
from app.hardware.base import ModuleDriver


class CameraDriver(ModuleDriver):
    type_code = "CAM"
    name = "摄像头模块"
    category = "camera"
    protocol = "csi"
    driver_key = "driver.camera.v1"
    description = "CSI/USB 摄像头，输出 JPEG，不产生数值遥测"
    metrics_schema: list[dict] = []
