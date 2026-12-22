"""What the evaluation scripts share: the frozen snapshot, the labeled cases, the service."""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.chat import Source
from abb_contracts.snapshots import SnapshotStatus
from abb_rag.answer_model import OpenAIAnswerModel
from abb_rag.answering import AnswerService
from abb_rag.config import Settings
from abb_rag.db import create_engine, create_sessionmaker
from abb_rag.embeddings import OpenAIEmbedder
from abb_rag.guardrails import OpenAIModerator
from abb_rag.models import Dataset
from abb_rag.retrieval import HybridConfig

EVAL = Path(__file__).resolve().parents[1] / "eval"
LOCAL_DATABASE = "postgresql+asyncpg://rag_svc:rag_local@127.0.0.1:5433/abb"
# The labels were checked against this export (eval/README.md). A refresh makes newer data
# the default, so the evaluation names its snapshot instead of taking the default one.
FROZEN_CHECKSUM = "sha256:7bd85c339f86cb7a109b8496232bd373b42f212e9a6e2d1a2f6887d3c1f98ff1"


def openai_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        sys.exit("OPENAI_API_KEY is not set; run with `uv run --env-file .env`.")
    return key


def local_settings() -> Settings:
    return Settings(database_url=os.environ.get("CHECK_DATABASE_URL", LOCAL_DATABASE))


def open_service(settings: Settings, key: str) -> AnswerService:
    """The answer service as the RAG service builds it, on the local database."""
    return AnswerService(
        sessions=create_sessionmaker(create_engine(settings.database_url)),
        embedder=OpenAIEmbedder(
            key,
            settings.embedding_model,
            settings.embedding_dimensions,
            settings.embedding_tokens_per_minute,
        ),
        model=OpenAIAnswerModel(
            key,
            settings.answer_model,
            settings.answer_max_output_tokens,
            settings.answer_reasoning_effort or None,
        ),
        moderator=OpenAIModerator(key, settings.moderation_model)
        if settings.moderation_model
        else None,
        passages=settings.answer_passages,
        followup_passages=settings.answer_followup_passages,
        search=HybridConfig.of(settings),
    )


async def frozen_dataset(session: AsyncSession) -> Dataset:
    query = (
        select(Dataset)
        .where(Dataset.checksum == FROZEN_CHECKSUM, Dataset.status == SnapshotStatus.READY)
        .order_by(Dataset.created_at.desc())
        .limit(1)
    )
    dataset = (await session.scalars(query)).first()
    if dataset is None:
        sys.exit("The frozen export is not indexed here; upload it first (eval/README.md).")
    return dataset


def load(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def dev_cases() -> list[dict[str, Any]]:
    """The cases for tuning."""
    return _cases("dev")


def holdout_cases() -> list[dict[str, Any]]:
    """The cases for the final check only. Changing anything to suit them would make them
    dev cases."""
    return _cases("holdout")


def _cases(split: str) -> list[dict[str, Any]]:
    files = sorted((EVAL / "cases").glob("*.jsonl"))
    return [case for path in files for case in load(path) if case["split"] == split]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def generated_cases(split: str) -> list[dict[str, Any]]:
    """Questions written from random passages (`make_cases.py`): "dev" or "holdout"."""
    return load(EVAL / "generated" / f"{split}.jsonl")


def holds_evidence(case: dict[str, Any], source: Source) -> bool:
    """Whether a passage comes from an evidence page and contains its quote. A generated case
    knows one page only, so there the same words on another page count too."""
    anywhere = "generated" in case.get("tags", [])
    return any(
        (anywhere or source.page_url == item["url"])
        and normalize(item["quote"]) in normalize(source.text)
        for item in case["evidence"]
        if item.get("quote")
    )
