"""Make room: when newer data is published, the oldest snapshots are retired.

A snapshot takes about 230 MB, most of it vectors and the keyword index. Conversations stay
pinned to their snapshot, and their citations must keep opening. So a retired snapshot keeps
the passages that an answer cited, with their pages, and loses everything else. Nothing more
can be asked of it. This is off unless `RAG_KEEP_SNAPSHOTS` says how many to keep.
"""

import logging
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_contracts.snapshots import SnapshotStatus
from abb_rag.models import Dataset, Export, Page, Passage, ServicePoint

log = logging.getLogger(__name__)


async def mark_cited(
    sessions: async_sessionmaker[AsyncSession], passage_ids: Sequence[UUID]
) -> None:
    """Note that an answer cites these passages, so that they outlive their snapshot. An
    answer is not worth losing over this: a failure is logged."""
    if not passage_ids:
        return
    try:
        async with sessions() as session, session.begin():
            await session.execute(
                update(Passage)
                .where(Passage.id.in_(passage_ids), Passage.cited.is_(False))
                .values(cited=True)
            )
    except Exception as exc:
        log.warning("could not mark cited passages: %s", type(exc).__name__)


async def retire_old(sessions: async_sessionmaker[AsyncSession], keep: int) -> list[UUID]:
    """Retire every ready snapshot but the `keep` published last, and empty failed ones
    from before them. Each is a transaction of its own."""
    async with sessions() as session:
        ready = (
            await session.scalars(
                select(Dataset)
                .where(Dataset.status == SnapshotStatus.READY)
                .order_by(Dataset.published_at.desc())
            )
        ).all()
        if not ready:
            return []
        failed = await session.scalars(
            select(Dataset.id).where(
                Dataset.status == SnapshotStatus.FAILED,
                Dataset.created_at < ready[0].created_at,
                exists().where(Passage.dataset_id == Dataset.id),
            )
        )
        old = [dataset.id for dataset in ready[max(keep, 1) :]]
        emptied = list(failed)
    for dataset_id in [*old, *emptied]:
        async with sessions() as session, session.begin():
            await _shrink(session, dataset_id)
            if dataset_id in old:
                await session.execute(
                    update(Dataset)
                    .where(Dataset.id == dataset_id)
                    .values(status=SnapshotStatus.RETIRED)
                )
        log.info("snapshot %s was retired to make room", dataset_id)
    return old


async def _shrink(session: AsyncSession, dataset_id: UUID) -> None:
    """Delete what no citation needs. Passages go first: pages and points hold them."""
    await session.execute(
        delete(Passage).where(Passage.dataset_id == dataset_id, Passage.cited.is_(False))
    )
    await session.execute(
        update(Passage).where(Passage.dataset_id == dataset_id).values(embedding=None, lexical=None)
    )
    for table, needed in (
        (Page, exists().where(Passage.page_id == Page.id)),
        (ServicePoint, exists().where(Passage.service_point_id == ServicePoint.id)),
    ):
        await session.execute(delete(table).where(table.dataset_id == dataset_id, ~needed))
    await session.execute(delete(Export).where(Export.dataset_id == dataset_id))
