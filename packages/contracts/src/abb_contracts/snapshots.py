from datetime import datetime
from enum import StrEnum
from uuid import UUID

from abb_contracts.base import Contract


class SnapshotStatus(StrEnum):
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class SnapshotSource(StrEnum):
    UPLOAD = "upload"
    REFRESH = "refresh"


class SnapshotSummary(Contract):
    """One indexed copy of the ABB corpus. Conversations are pinned to a `dataset_id`."""

    dataset_id: UUID
    status: SnapshotStatus
    source: SnapshotSource
    checksum: str
    collected_at: datetime | None
    created_at: datetime
    published_at: datetime | None
    page_count: int
    passage_count: int
    embedding_model: str
    embedding_dimensions: int


class SnapshotList(Contract):
    """All snapshots, newest first, plus the one new chats should use by default."""

    snapshots: list[SnapshotSummary]
    default_dataset_id: UUID | None
