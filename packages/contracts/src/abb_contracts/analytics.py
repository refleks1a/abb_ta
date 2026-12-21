"""Interaction analytics: questions over time by outcome, for the chart."""

from datetime import datetime
from typing import Literal

from abb_contracts.base import Contract

Bucket = Literal["hour", "day"]


class InteractionCounts(Contract):
    """Questions by outcome. `not_found` counts completed answers that cited no source;
    `in_progress` counts answers still streaming."""

    total: int
    completed: int
    interrupted: int
    failed: int
    in_progress: int
    not_found: int
    median_first_text_ms: float | None


class InteractionBucket(InteractionCounts):
    start: datetime


class InteractionStats(Contract):
    bucket: Bucket
    time_zone: str
    since: datetime
    buckets: list[InteractionBucket]
    totals: InteractionCounts
