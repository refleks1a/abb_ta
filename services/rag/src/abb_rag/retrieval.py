"""Dense retrieval over one snapshot: exact cosine search (the first baseline)."""

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.chat import SavedPassage, Source
from abb_contracts.snapshots import PassageType, SnapshotStatus
from abb_rag.embeddings import Embedder
from abb_rag.models import Dataset, Page, Passage


async def ready_dataset(session: AsyncSession, dataset_id: UUID, embedder: Embedder) -> Dataset:
    """The snapshot, if it is ready and was embedded the way queries will be."""
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such snapshot.")
    if dataset.status != SnapshotStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Snapshot is {dataset.status}.")
    if (dataset.embedding_model, dataset.embedding_dimensions) != (
        embedder.model,
        embedder.dimensions,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Snapshot was embedded with {dataset.embedding_model}, not {embedder.model}.",
        )
    return dataset


async def nearest(
    session: AsyncSession, dataset_id: UUID, vector: list[float], limit: int
) -> list[Source]:
    """The `limit` passages closest to `vector`, numbered from 1 in rank order."""
    distance = Passage.embedding.cosine_distance(vector).label("distance")
    query = (
        select(Passage, Page, distance)
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.dataset_id == dataset_id)
        .order_by(distance)
        .limit(limit)
    )
    rows = (await session.execute(query)).all()
    return [
        Source(
            **saved(passage, page).model_dump(),
            number=number,
            score=1.0 - float(cosine_distance),
        )
        for number, (passage, page, cosine_distance) in enumerate(rows, 1)
    ]


async def saved_passage(session: AsyncSession, passage_id: UUID) -> SavedPassage | None:
    row = (
        await session.execute(
            select(Passage, Page)
            .join(Page, Passage.page_id == Page.id)
            .where(Passage.id == passage_id)
        )
    ).first()
    return saved(*row) if row else None


def saved(passage: Passage, page: Page) -> SavedPassage:
    return SavedPassage(
        passage_id=passage.id,
        dataset_id=passage.dataset_id,
        passage_type=PassageType(passage.passage_type),
        heading_path=list(passage.heading_path),
        text=passage.display_text,
        page_url=page.url,
        page_title=page.title,
        language=page.language,
        collected_at=page.collected_at,
    )
