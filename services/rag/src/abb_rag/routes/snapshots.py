from fastapi import APIRouter
from sqlalchemy import select

from abb_contracts.snapshots import SnapshotList, SnapshotSource, SnapshotStatus, SnapshotSummary
from abb_rag.db import SessionDep
from abb_rag.models import Dataset

router = APIRouter(tags=["snapshots"])


@router.get("/snapshots")
async def list_snapshots(session: SessionDep) -> SnapshotList:
    """All snapshots, newest first. The default for new chats is the latest published one."""
    datasets = (await session.scalars(select(Dataset).order_by(Dataset.created_at.desc()))).all()
    summaries = [_summary(dataset) for dataset in datasets]
    published = [s for s in summaries if s.status is SnapshotStatus.READY and s.published_at]
    default = max(published, key=lambda s: s.published_at or s.created_at, default=None)
    return SnapshotList(
        snapshots=summaries, default_dataset_id=default.dataset_id if default else None
    )


def _summary(dataset: Dataset) -> SnapshotSummary:
    return SnapshotSummary(
        dataset_id=dataset.id,
        status=SnapshotStatus(dataset.status),
        source=SnapshotSource(dataset.source),
        checksum=dataset.checksum,
        collected_at=dataset.collected_at,
        created_at=dataset.created_at,
        published_at=dataset.published_at,
        page_count=dataset.page_count,
        passage_count=dataset.passage_count,
        embedding_model=dataset.embedding_model,
        embedding_dimensions=dataset.embedding_dimensions,
    )
