"""Interaction analytics: questions over time by outcome, and the recent questions."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import ColumnElement, and_, func, not_, or_, select, text, tuple_

from abb_api.db import SessionDep
from abb_api.identity import OperatorDep
from abb_api.models import Message
from abb_contracts.analytics import (
    Bucket,
    InteractionBucket,
    InteractionCounts,
    InteractionStats,
    Outcome,
    RecentQuestion,
    RecentQuestions,
)
from abb_contracts.chat import Comparison, Guardrail, Redaction, ReplyType

router = APIRouter(tags=["analytics"])

_COUNTS = """
    count(*) AS total,
    count(*) FILTER (WHERE status = 'completed') AS completed,
    count(*) FILTER (WHERE status = 'interrupted') AS interrupted,
    count(*) FILTER (WHERE status = 'failed') AS failed,
    count(*) FILTER (WHERE status = 'streaming') AS in_progress,
    count(*) FILTER (
        WHERE status = 'completed' AND answer_found IS FALSE
        AND guardrail IS DISTINCT FROM 'moderation'
        AND (reply_type IS NULL OR reply_type NOT IN ('clarification', 'location_request'))
    ) AS not_found,
    count(*) FILTER (
        WHERE status = 'completed' AND reply_type IN ('clarification', 'location_request')
    ) AS clarified,
    count(*) FILTER (WHERE status = 'completed' AND guardrail = 'moderation') AS declined,
    percentile_cont(0.5) WITHIN GROUP (
        ORDER BY extract(epoch FROM first_token_at - asked_at) * 1000
    ) FILTER (WHERE first_token_at IS NOT NULL) AS median_first_text_ms
"""
# Every hour or day of the window, empty ones included, so the chart's time axis is even.
# Buckets are truncated in local time, then turned back into instants.
BUCKETS = text(f"""
    WITH series AS (
        SELECT generate_series(
            date_trunc(:bucket, CAST(:since AS timestamptz) AT TIME ZONE :tz),
            date_trunc(:bucket, CAST(:now AS timestamptz) AT TIME ZONE :tz),
            CAST('1 ' || :bucket AS interval)
        ) AS local_start
    ),
    counted AS (
        SELECT date_trunc(:bucket, asked_at AT TIME ZONE :tz) AS local_start, {_COUNTS}
        FROM app.messages WHERE asked_at >= :since
        GROUP BY 1
    )
    SELECT series.local_start AT TIME ZONE :tz AS start, counted.*
    FROM series LEFT JOIN counted USING (local_start)
    ORDER BY series.local_start
""")
TOTALS = text(f"SELECT {_COUNTS} FROM app.messages WHERE asked_at >= :since")


@router.get("/analytics/interactions")
async def interactions(
    session: SessionDep,
    _operator: OperatorDep,
    bucket: Bucket = "hour",
    tz: Annotated[str, Query(description="IANA time zone for bucket boundaries")] = "UTC",
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> InteractionStats:
    """Questions in the last `days`, per hour or day in the viewer's time zone, by outcome:
    completed, interrupted, failed, still streaming, and completed without a source.
    Every bucket of the window is listed, with zeros where nothing was asked."""
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown time zone: {tz}"
        ) from exc
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    rows = (
        await session.execute(BUCKETS, {"bucket": bucket, "tz": tz, "since": since, "now": now})
    ).all()
    totals = (await session.execute(TOTALS, {"since": since})).one()
    return InteractionStats(
        bucket=bucket,
        time_zone=tz,
        since=since,
        buckets=[InteractionBucket(start=row.start, **_counts(row._mapping)) for row in rows],
        totals=InteractionCounts(**_counts(totals._mapping)),
    )


def _counts(row: Any) -> dict[str, Any]:
    median = row["median_first_text_ms"]
    return {  # an empty bucket has no counted row: its counts are NULL
        "total": row["total"] or 0,
        "completed": row["completed"] or 0,
        "interrupted": row["interrupted"] or 0,
        "failed": row["failed"] or 0,
        "in_progress": row["in_progress"] or 0,
        "not_found": row["not_found"] or 0,
        "declined": row["declined"] or 0,
        "clarified": row["clarified"] or 0,
        "median_first_text_ms": round(float(median)) if median is not None else None,
    }


_DECLINED = Message.guardrail == Guardrail.MODERATION
ASKED_BACK = (ReplyType.CLARIFICATION, ReplyType.LOCATION_REQUEST)
_CLARIFIED = func.coalesce(Message.reply_type, "").in_(ASKED_BACK)
OUTCOMES: dict[Outcome, ColumnElement[bool]] = {
    Outcome.ANSWERED: and_(Message.status == "completed", Message.answer_found.is_(True)),
    Outcome.NOT_FOUND: and_(
        Message.status == "completed",
        Message.answer_found.is_(False),
        Message.guardrail.is_distinct_from(Guardrail.MODERATION),
        not_(_CLARIFIED),
    ),
    Outcome.CLARIFIED: and_(Message.status == "completed", _CLARIFIED),
    Outcome.DECLINED: and_(Message.status == "completed", _DECLINED),
    Outcome.STOPPED: Message.status == "interrupted",
    Outcome.FAILED: Message.status == "failed",
    Outcome.IN_PROGRESS: Message.status == "streaming",
}


def outcome_of(message: Message) -> Outcome:
    """The same rules as `OUTCOMES`, for one loaded message."""
    if message.status == "streaming":
        return Outcome.IN_PROGRESS
    if message.status == "interrupted":
        return Outcome.STOPPED
    if message.status == "failed":
        return Outcome.FAILED
    if message.guardrail == Guardrail.MODERATION:
        return Outcome.DECLINED
    if message.reply_type in ASKED_BACK:
        return Outcome.CLARIFIED
    return Outcome.ANSWERED if message.answer_found else Outcome.NOT_FOUND


@router.get("/messages")
async def recent_questions(
    session: SessionDep,
    _operator: OperatorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    before: Annotated[UUID | None, Query(description="`next_before` of the previous page")] = None,
    outcome: Annotated[list[Outcome] | None, Query(description="Keep only these outcomes")] = None,
) -> RecentQuestions:
    """Stored questions and answers, newest first, one page at a time: an operator's view
    of every interaction."""
    query = select(Message).order_by(Message.asked_at.desc(), Message.id.desc())
    if outcome:
        query = query.where(or_(*(OUTCOMES[value] for value in outcome)))
    if before is not None:
        anchor = await session.get(Message, before)
        if anchor is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No such message.")
        query = query.where(
            tuple_(Message.asked_at, Message.id) < tuple_(anchor.asked_at, anchor.id)
        )
    rows = list((await session.scalars(query.limit(limit + 1))).all())
    page = rows[:limit]
    return RecentQuestions(
        questions=[recent(message) for message in page],
        next_before=page[-1].id if len(rows) > limit else None,
    )


def recent(message: Message) -> RecentQuestion:
    """A stored question as the operator's table and its own conversation show it."""
    first_text = message.first_token_at
    return RecentQuestion(
        message_id=message.id,
        conversation_id=message.conversation_id,
        asked_at=message.asked_at,
        question=message.question,
        answer=message.answer,
        outcome=outcome_of(message),
        first_text_ms=round((first_text - message.asked_at).total_seconds() * 1000)
        if first_text
        else None,
        cited_passage_ids=message.cited_passage_ids,
        redactions=[Redaction(value) for value in message.redactions],
        error=message.error,
        options=message.options,
        comparison=Comparison.model_validate(message.comparison) if message.comparison else None,
    )
