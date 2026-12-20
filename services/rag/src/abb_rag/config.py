from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """RAG service configuration, read from `RAG_*` environment variables."""

    model_config = SettingsConfigDict(env_prefix="RAG_", env_file=".env", extra="ignore")

    database_url: str = Field(description="SQLAlchemy URL for the rag_svc role, asyncpg driver")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    embedding_tokens_per_minute: int = Field(
        default=900_000, description="Stay under the OpenAI account's embedding TPM limit"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
