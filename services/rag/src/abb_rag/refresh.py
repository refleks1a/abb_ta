"""Refresh jobs: at most one at a time, worked on by a separate crawler.

The worker asks for a job, reports progress, and hands over the export, which is indexed like
an upload. Nothing here touches the snapshot in use, so a refresh that fails at any point
leaves every chat and citation as it was.
"""

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.export import DatasetExport
from abb_contracts.refresh import CrawlProgress, CrawlStep, RefreshJob, RefreshStage
from abb_contracts.snapshots import SnapshotStatus
from abb_rag import telemetry
from abb_rag.models import Dataset, Refresh, ServicePoint

log = logging.getLogger(__name__)

ACTIVE = (RefreshStage.QUEUED, RefreshStage.CRAWLING, RefreshStage.INDEXING)
# The worker reports every few seconds; after this long without a word it is gone.
SILENCE = timedelta(minutes=2)
# Kinds of places with at least this many entries are also counted on their own.
MANY = 100
KINDS = {"branch": "branches", "atm": "ATMs", "payment_terminal": "payment terminals"}
NO_WORKER = "No refresh worker picked this up. Is the `refresh` service running?"
WORKER_GONE = "The refresh worker stopped before it finished."


async def start(session: AsyncSession) -> tuple[Refresh, bool]:
    """The running refresh, or a new one, and whether it is new."""
    running = await active(session)
    if running:
        return running, False
    # By this service's clock, as silence is measured with it; the database's may differ.
    job = Refresh(id=uuid4(), stage=RefreshStage.QUEUED, created_at=datetime.now(UTC))
    session.add(job)
    try:
        await session.commit()
    except IntegrityError:  # someone clicked at the same moment; theirs is the one
        await session.rollback()
        other = await active(session)
        if other is None:
            raise
        return other, False
    await session.refresh(job)
    return job, True


async def active(session: AsyncSession) -> Refresh | None:
    job = await latest(session)
    return job if job is not None and job.stage in ACTIVE else None


async def latest(session: AsyncSession) -> Refresh | None:
    """The last refresh, brought up to date first: indexing may have ended, or the worker may
    have died without a word."""
    # Locked, so that of several requests at once only one notes (and counts) how it ended.
    query = select(Refresh).order_by(Refresh.created_at.desc()).limit(1).with_for_update()
    job = (await session.scalars(query.execution_options(populate_existing=True))).first()
    if job is None or job.stage not in ACTIVE:
        return job
    now = datetime.now(UTC)
    if job.stage == RefreshStage.INDEXING:
        dataset = await session.get(Dataset, job.dataset_id, populate_existing=True)
        if dataset is not None and dataset.status == SnapshotStatus.INDEXING:
            job.done, job.total = dataset.embedded_count, dataset.passage_count
        elif dataset is not None and dataset.status == SnapshotStatus.READY:
            job.done, job.total = dataset.embedded_count, dataset.passage_count
            job.stage, job.finished_at = RefreshStage.READY, dataset.published_at or now
            telemetry.REFRESHES.labels("ready").inc()
        else:
            _fail(job, (dataset.error if dataset else None) or "The new snapshot is gone.")
    elif now - (job.seen_at or job.created_at) > SILENCE:
        _fail(job, WORKER_GONE if job.stage == RefreshStage.CRAWLING else NO_WORKER)
    await session.commit()
    return job


async def claim(session: AsyncSession) -> Refresh | None:
    """Give the waiting refresh to the worker that asks; only one worker can get it."""
    waiting = (
        select(Refresh.id)
        .where(Refresh.stage == RefreshStage.QUEUED)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    claimed = await session.execute(
        update(Refresh)
        .where(Refresh.id == waiting)
        .values(stage=RefreshStage.CRAWLING, step=CrawlStep.RUNTIME, seen_at=datetime.now(UTC))
        .returning(Refresh.id)
    )
    job_id = claimed.scalar_one_or_none()
    await session.commit()
    return await session.get(Refresh, job_id, populate_existing=True) if job_id else None


async def crawling(session: AsyncSession, job_id: UUID) -> Refresh | None:
    """The refresh if it is still being crawled. A worker whose job was given up on in the
    meantime finds None, and stops."""
    job = await latest(session)
    if job is None or job.id != job_id or job.stage != RefreshStage.CRAWLING:
        return None
    return job


async def report(session: AsyncSession, job: Refresh, progress: CrawlProgress) -> None:
    job.step, job.done, job.total = progress.step, progress.done, progress.total
    job.seen_at = datetime.now(UTC)
    await session.commit()


async def fail(session: AsyncSession, job: Refresh, reason: str) -> None:
    _fail(job, reason)
    await session.commit()


def _fail(job: Refresh, reason: str) -> None:
    log.warning("refresh %s failed: %s", job.id, reason)
    telemetry.REFRESHES.labels("failed").inc()
    job.stage, job.error, job.finished_at = RefreshStage.FAILED, reason, datetime.now(UTC)


async def too_small(
    session: AsyncSession, crawled: DatasetExport, current: Dataset | None, share: float
) -> str | None:
    """Why an export should not replace the current one, when it has far fewer pages, or
    branches and ATMs: the site was down, or answered with errors, for part of the crawl."""
    if current is None:
        return None
    count = select(ServicePoint.kind, func.count()).group_by(ServicePoint.kind)
    rows = await session.execute(count.where(ServicePoint.dataset_id == current.id))
    before = {kind: number for kind, number in rows}
    now = Counter(point.kind.value for point in crawled.service_points)
    # The lists of branches and ATMs count as pages of the snapshot, though not of the export.
    lists = {point.source_url for point in crawled.service_points}
    pages = len({page.canonical_url for page in crawled.pages} | lists)
    compared = [
        (pages, current.page_count, "pages"),
        (now.total(), sum(before.values()), "branches and ATMs"),
        # In the total, 2,800 ATMs would hide that every branch is gone.
        *((now[kind], before.get(kind, 0), what) for kind, what in KINDS.items()),
    ]
    for index, (found, used, what) in enumerate(compared):
        if found < used * share and (index < 2 or used >= MANY):
            return (
                f"The crawl returned only {found:,} {what}, against {used:,} in the data in "
                "use, which stays."
            )
    return None


def as_job(job: Refresh) -> RefreshJob:
    return RefreshJob(
        job_id=job.id,
        stage=RefreshStage(job.stage),
        step=CrawlStep(job.step) if job.step else None,
        done=job.done,
        total=job.total,
        created_at=job.created_at,
        finished_at=job.finished_at,
        dataset_id=job.dataset_id,
        error=job.error,
    )
