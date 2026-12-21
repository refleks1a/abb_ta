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
    answer_model: str = Field(
        default="gpt-6-luna", description="OpenAI chat model that writes answers"
    )
    answer_passages: int = Field(default=8, ge=1, le=20, description="Passages sent per answer")
    answer_max_output_tokens: int = Field(
        default=1000, description="Cap on answer tokens, including any reasoning tokens"
    )
    moderation_model: str | None = Field(
        default="omni-moderation-latest",
        description="OpenAI moderation model that screens questions; empty turns screening off",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
