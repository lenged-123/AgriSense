"""全局配置。所有可变参数集中在此，代码里不出现硬编码路径与密钥。"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录：app/core/config.py -> parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "dev"
    app_name: str = "农作物监测系统"
    version: str = "0.1.0"

    # 安全
    secret_key: str = "dev-secret-change-me-in-production"
    token_expire_hours: int = 8

    # 存储
    database_url: str = f"sqlite:///{(DATA_DIR / 'db.sqlite3').as_posix()}"
    media_root: str = str(MEDIA_DIR)
    media_max_bytes: int = 2 * 1024 * 1024
    media_allowed_types: tuple[str, ...] = ("image/jpeg", "image/png")

    # 推理服务
    infer_base_url: str = "http://127.0.0.1:8001"
    infer_timeout: float = 10.0
    infer_retry: int = 3

    # 业务阈值
    conf_threshold: float = 0.45
    alert_cooldown_min: int = 30

    @property
    def is_dev(self) -> bool:
        return self.app_env.lower() in ("dev", "development", "local")

    @property
    def media_path(self) -> Path:
        return Path(self.media_root)


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.media_path.mkdir(parents=True, exist_ok=True)
