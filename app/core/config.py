import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


env_suffix = os.getenv("APP_ENV", "")
env_file_name = ".env.docker" if env_suffix == "docker" else ".env"

class Settings(BaseSettings):
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "FRIDA-API"

    ACCESS_TOKEN_SECRET_KEY: str = Field(..., min_length=1)
    REFRESH_TOKEN_SECRET_KEY: str = Field(..., min_length=1)
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 10080 # 7 days
    DEBUG: bool

    # Database
    DB: str
    DB_USER: str
    DB_PASSWORD: str
    DB_HOST: str
    DB_PORT: int = 5432

    @property
    def DATABASE_URI(self) -> str:
        return (
            "postgresql+asyncpg://"
            f"{self.DB_USER}:{self.DB_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB}"
        )

    model_config = SettingsConfigDict(
        case_sensitive=True, 
        env_file=env_file_name,
        extra="ignore"
    )

settings = Settings()
