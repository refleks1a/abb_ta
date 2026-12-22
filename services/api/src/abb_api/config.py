from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import Field, field_validator, model_validator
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
    metrics_port: int | None = Field(
        default=None, description="Serve Prometheus metrics on this port; unset turns them off"
    )
    firebase_project_id: str | None = Field(
        default=None, description="Turns accounts on. Without it there are none: all is open"
    )
    firebase_api_key: str | None = Field(default=None, description="Public web API key")
    firebase_auth_domain: str | None = None
    firebase_app_id: str | None = None
    operator_ids: str = Field(
        default="", description="Account IDs of the operators, separated by commas"
    )

    @field_validator("static_dir", "firebase_project_id", "metrics_port", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if value == "" else value  # Compose passes unset variables as ""

    @model_validator(mode="after")
    def _complete_firebase_config(self) -> Self:
        parts = (self.firebase_api_key, self.firebase_auth_domain, self.firebase_app_id)
        if self.accounts_enabled and not all(parts):
            raise ValueError("accounts need all four APP_FIREBASE_* settings")
        return self

    @property
    def accounts_enabled(self) -> bool:
        return self.firebase_project_id is not None

    @property
    def operators(self) -> frozenset[str]:
        return frozenset(filter(None, (part.strip() for part in self.operator_ids.split(","))))


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
