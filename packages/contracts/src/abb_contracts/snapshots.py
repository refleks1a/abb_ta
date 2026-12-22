from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field

from abb_contracts.base import Contract


class SnapshotStatus(StrEnum):
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"
    RETIRED = "retired"  # replaced; only cited passages remain, for the conversations on it


class SnapshotSource(StrEnum):
    UPLOAD = "upload"
    REFRESH = "refresh"


class SnapshotSummary(Contract):
    """One indexed copy of the ABB corpus. Conversations are pinned to a `dataset_id`.

    While indexing, `embedded_count` of `passage_count` passages have vectors; `error` says
    why a failed snapshot failed. `export_bytes` is the size of the stored export, when any
    browser can take it over.
    """

    dataset_id: UUID
    status: SnapshotStatus
    source: SnapshotSource
    checksum: str
    collected_at: datetime | None
    created_at: datetime
    published_at: datetime | None
    page_count: int
    passage_count: int
    embedded_count: int = 0
    embedding_model: str
    embedding_dimensions: int
    error: str | None = None
    export_bytes: int | None = None


class SnapshotList(Contract):
    """All snapshots, newest first, plus the one new chats should use by default."""

    snapshots: list[SnapshotSummary]
    default_dataset_id: UUID | None


class CardType(StrEnum):
    CREDIT = "credit"
    DEBIT = "debit"


class CardSummary(Contract):
    """A personal card with its own page in the snapshot. `card_id` is that page's place in
    the site ("kredit-kartlari/tamkart-max"), the same in every language and snapshot."""

    card_id: str
    name: str
    card_type: CardType


class CardList(Contract):
    cards: list[CardSummary]


class PassageType(StrEnum):
    PROSE = "prose"
    FAQ = "faq"
    TABLE = "table"
    SERVICE_POINT = "service_point"


class SearchMode(StrEnum):
    """`dense`: embedding similarity only (the first baseline). `hybrid`: embedding and
    keyword search per language, fused by rank, with duplicates removed."""

    DENSE = "dense"
    HYBRID = "hybrid"


class SearchRequest(Contract):
    """Passage search over one snapshot; the default snapshot when `dataset_id` is absent."""

    query: Annotated[str, Field(min_length=1, max_length=2000)]
    dataset_id: UUID | None = None
    limit: Annotated[int, Field(ge=1, le=50)] = 10
    mode: SearchMode = SearchMode.HYBRID


class SearchHit(Contract):
    passage_id: UUID
    score: Annotated[
        float,
        Field(description="Higher is closer: cosine similarity (dense) or fused rank (hybrid)"),
    ]
    passage_type: PassageType
    heading_path: list[str]
    text: str
    page_url: str
    page_title: str
    language: str
    collected_at: datetime


class SearchResponse(Contract):
    dataset_id: UUID
    query: str
    mode: SearchMode
    embedding_model: str
    hits: list[SearchHit]
