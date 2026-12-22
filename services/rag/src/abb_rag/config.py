from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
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
    answer_reasoning_effort: str | None = Field(
        default="none",
        description="Reasoning effort of the answer model. gpt-6-luna allows only `none` with "
        "tools; empty leaves the setting out, for models without it",
    )
    answer_passages: int = Field(default=8, ge=1, le=20, description="Passages sent per answer")
    search_candidates_per_language: int = Field(
        default=40, ge=1, le=100, description="Dense and keyword candidates per language"
    )
    search_other_language_weight: float = Field(
        default=0.5,
        ge=0,
        le=1,
        description="Fusion weight of candidates in other languages than the question's",
    )
    search_sibling_hits: int = Field(
        default=2,
        ge=0,
        le=8,
        description="Top non-Azerbaijani hits whose Azerbaijani version joins the results",
    )
    answer_followup_passages: int = Field(
        default=4,
        ge=0,
        le=20,
        description="Extra passages for a follow-up, found by its question joined to the "
        "earlier ones",
    )
    search_reserved_keyword_hits: int = Field(
        default=3,
        ge=0,
        le=8,
        description="Best keyword matches in the question's language that always have a place",
    )
    answer_max_output_tokens: int = Field(
        default=2500, description="Cap on answer tokens, including any reasoning tokens"
    )
    metrics_port: int | None = Field(
        default=None, description="Serve Prometheus metrics on this port; unset turns them off"
    )
    keep_snapshots: int | None = Field(
        default=None,
        ge=1,
        description="Ready snapshots to keep; older ones are retired when a new one is "
        "published, and keep only their cited passages. Unset keeps everything",
    )
    refresh_job: str | None = Field(
        default=None,
        description="The Cloud Run job to start for a refresh, as projects/…/locations/…/jobs/…. "
        "Unset, a worker that is always running is expected to ask for work",
    )
    refresh_min_share: float = Field(
        default=0.8,
        ge=0,
        le=1,
        description="A refresh with a smaller share of the current page count is refused",
    )
    moderation_model: str | None = Field(
        default="omni-moderation-latest",
        description="OpenAI moderation model that screens questions; empty turns screening off",
    )

    @field_validator("keep_snapshots", "refresh_job", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if value == "" else value  # Compose passes unset variables as ""


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
