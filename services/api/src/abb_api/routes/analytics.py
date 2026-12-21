"""Interaction analytics for the chart: questions over time by outcome."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import text

from abb_api.db import SessionDep
from abb_contracts.analytics import Bucket, InteractionBucket, InteractionCounts, InteractionStats

router = APIRouter(tags=["analytics"])

_COUNTS = """
    count(*) AS total,
    count(*) FILTER (WHERE status = 'completed') AS completed,
    count(*) FILTER (WHERE status = 'interrupted') AS interrupted,
    count(*) FILTER (WHERE status = 'failed') AS failed,
    count(*) FILTER (WHERE status = 'streaming') AS in_progress,
    count(*) FILTER (WHERE status = 'completed' AND answer_found IS FALSE) AS not_found,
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
        "median_first_text_ms": round(float(median)) if median is not None else None,
    }
