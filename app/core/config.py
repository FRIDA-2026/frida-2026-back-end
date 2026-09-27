import os
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env_suffix = os.getenv("APP_ENV", "")
env_file_name = ".env.docker" if env_suffix == "docker" else ".env"


class Settings(BaseSettings):
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "FRIDA-API"
    APP_ENV: str = "local"
    STATIC_DIR: Path = BASE_DIR / "static"
    UPLOAD_DIR: Path = STATIC_DIR / "uploads" / "datasets"
    TEMP_DIR: Path = BASE_DIR / ".temp"
    PROCESSED_DIR: Path = BASE_DIR / ".processed"
    CERTIFICATES_DIR: Path = BASE_DIR / ".certificates"

    # Certificates
    PLATFORM_NAME: str = "FRIDA"

    # Celery
    CELERY_BROKER_URL: str = "amqp://guest:guest@localhost:5672//"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/0"
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_TASK_ALWAYS_EAGER: bool = False

    # Encryption
    ENCRYPTION_KEY_TTL_SECONDS: int = 60 * 15
    BENCHMARK_MODE: bool = False
    BENCHMARK_DISABLE_UPLOAD_ENCRYPTION: bool = False

    # Dataset processing.
    LARGE_DATASET_THRESHOLD_MB: int = 20
    MAX_UPLOAD_SIZE_MB: int = 500
    STREAM_BATCH_SIZE: int = 50_000
    POLARS_MAX_MEMORY_MB: int = 2048

    ACCESS_TOKEN_SECRET_KEY: str = Field(..., min_length=1)
    REFRESH_TOKEN_SECRET_KEY: str = Field(..., min_length=1)
    EMAIL_TOKEN_SECRET_KEY: str = Field(..., min_length=1)
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 10080  # 7 days
    DEBUG: bool = False
    RUN_SEED_DATA: bool = False

    # Email Settings
    MAIL_USERNAME: str | None = None
    MAIL_PASSWORD: str | None = None
    MAIL_FROM: str | None = None
    MAIL_PORT: int = 587
    MAIL_SERVER: str | None = None
    MAIL_FROM_NAME: str = "FRIDA"
    MAIL_STARTTLS: bool = True
    MAIL_SSL_TLS: bool = False
    USE_CREDENTIALS: bool = True
    VALIDATE_CERTS: bool = True

    FRONTEND_URL: str = "http://localhost:3000"
    RELOAD: bool = False

    # Database
    DB: str
    DB_USER: str
    DB_PASSWORD: str
    DB_HOST: str
    DB_PORT: int = 5432

    @property
    def DATABASE_URI(self) -> str:  # noqa: N802  # widely referenced as settings.DATABASE_URI
        return f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB}"

    @property
    def upload_encryption_enabled(self) -> bool:
        return not self.BENCHMARK_DISABLE_UPLOAD_ENCRYPTION

    @model_validator(mode="after")
    def validate_benchmark_settings(self):
        if self.BENCHMARK_DISABLE_UPLOAD_ENCRYPTION and not self.BENCHMARK_MODE:
            raise ValueError("BENCHMARK_DISABLE_UPLOAD_ENCRYPTION requires BENCHMARK_MODE=true.")
        return self

    model_config = SettingsConfigDict(case_sensitive=True, env_file=env_file_name, extra="ignore")


settings = Settings()
