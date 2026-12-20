from pydantic import BaseModel, ConfigDict


class Contract(BaseModel):
    """Base for cross-service payloads: reject unknown fields so drift fails loudly."""

    model_config = ConfigDict(extra="forbid", frozen=True)
