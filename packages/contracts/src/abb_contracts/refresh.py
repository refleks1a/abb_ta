"""Refresh from ABB: a crawl in the background whose export becomes a new snapshot.

queued → crawling → indexing → ready, or failed at any step. The snapshot in use stays until
the new one is ready.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field

from abb_contracts.base import Contract


class RefreshStage(StrEnum):
    QUEUED = "queued"
    CRAWLING = "crawling"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class CrawlStep(StrEnum):
    """What the crawl is fetching: branch lists and rates, the pages, then linked PDFs."""

    RUNTIME = "runtime"
    PAGES = "pages"
    DOCUMENTS = "documents"


class RefreshJob(Contract):
    """One refresh. `done` of `total` counts what `step` fetches while crawling, and passages
    with a vector while indexing. `dataset_id` is the new snapshot, once there is one."""

    job_id: UUID
    stage: RefreshStage
    step: CrawlStep | None
    done: int
    total: int
    created_at: datetime
    finished_at: datetime | None
    dataset_id: UUID | None
    error: str | None


class RefreshStatus(Contract):
    """The refresh that is running, or else the last one; null when there never was one."""

    job: RefreshJob | None


class CrawlProgress(Contract):
    """Worker → RAG: how far the crawl is. Sent every few seconds, it also shows that the
    worker is alive."""

    step: CrawlStep
    done: Annotated[int, Field(ge=0)] = 0
    total: Annotated[int, Field(ge=0)] = 0


class CrawlFailure(Contract):
    """Worker → RAG: why the crawl did not finish."""

    error: Annotated[str, Field(max_length=500)]
