from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application API configuration, read from `APP_*` environment variables."""

    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")

    database_url: str = Field(description="SQLAlchemy URL for the app_svc role, asyncpg driver")
    rag_url: str = "http://localhost:8001"
    rag_timeout_seconds: float = 10.0
    static_dir: Path | None = Field(
        default=None, description="Built frontend to serve at /, when present"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
