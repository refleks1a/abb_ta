"""Dense retrieval: exact cosine search over one snapshot's passages (the first baseline)."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from abb_contracts.snapshots import (
    PassageType,
    SearchHit,
    SearchRequest,
    SearchResponse,
    SnapshotStatus,
)
from abb_rag.db import SessionDep
from abb_rag.embeddings import EmbeddingError
from abb_rag.models import Dataset, Page, Passage
from abb_rag.routes.snapshots import IndexerDep, default_dataset

router = APIRouter(tags=["search"])


@router.post("/search")
async def search(body: SearchRequest, session: SessionDep, indexer: IndexerDep) -> SearchResponse:
    dataset = (
        await session.get(Dataset, body.dataset_id)
        if body.dataset_id
        else await default_dataset(session)
    )
    if dataset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No ready snapshot to search.")
    if dataset.status != SnapshotStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Snapshot is {dataset.status}.")
    embedder = indexer.embedder
    if (dataset.embedding_model, dataset.embedding_dimensions) != (
        embedder.model,
        embedder.dimensions,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Snapshot was embedded with {dataset.embedding_model}, not {embedder.model}.",
        )
    try:
        [vector] = await embedder.embed([body.query])
    except EmbeddingError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    distance = Passage.embedding.cosine_distance(vector).label("distance")
    query = (
        select(Passage, Page, distance)
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.dataset_id == dataset.id)
        .order_by(distance)
        .limit(body.limit)
    )
    hits = [
        SearchHit(
            passage_id=passage.id,
            score=1.0 - float(cosine_distance),
            passage_type=PassageType(passage.passage_type),
            heading_path=list(passage.heading_path),
            text=passage.display_text,
            page_url=page.url,
            page_title=page.title,
            language=page.language,
            collected_at=page.collected_at,
        )
        for passage, page, cosine_distance in (await session.execute(query)).all()
    ]
    return SearchResponse(
        dataset_id=dataset.id, query=body.query, embedding_model=embedder.model, hits=hits
    )
