"""Interaction analytics: questions over time by outcome, and the recent questions."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from abb_contracts.base import Contract
from abb_contracts.chat import Comparison, Redaction

Bucket = Literal["hour", "day"]


class InteractionCounts(Contract):
    """Questions by outcome. `completed` includes `not_found` (completed answers that cited
    no source), `declined` (questions refused by the moderation check) and `clarified`
    (replies that asked back: which product, or where); `in_progress` counts answers still
    streaming."""

    total: int
    completed: int
    interrupted: int
    failed: int
    in_progress: int
    not_found: int
    declined: int
    clarified: int
    median_first_text_ms: float | None


class InteractionBucket(InteractionCounts):
    start: datetime


class InteractionStats(Contract):
    bucket: Bucket
    time_zone: str
    since: datetime
    buckets: list[InteractionBucket]
    totals: InteractionCounts


class Outcome(StrEnum):
    """What became of a question, as the table and its filters name it."""

    ANSWERED = "answered"
    NOT_FOUND = "not_found"
    DECLINED = "declined"
    CLARIFIED = "clarified"
    STOPPED = "stopped"
    FAILED = "failed"
    IN_PROGRESS = "in_progress"


class RecentQuestion(Contract):
    message_id: UUID
    conversation_id: UUID
    asked_at: datetime
    question: str
    answer: str
    outcome: Outcome
    first_text_ms: int | None
    cited_passage_ids: list[UUID]
    redactions: list[Redaction]
    error: str | None
    comparison: Comparison | None
    options: list[str]


class RecentQuestions(Contract):
    """Newest first. Pass `next_before` as `before` for the next page; null on the last."""

    questions: list[RecentQuestion]
    next_before: UUID | None
