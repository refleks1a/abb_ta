"""Snapshots: list, upload (which starts indexing), and status while indexing."""

import asyncio
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.snapshots import (
    CardList,
    SnapshotList,
    SnapshotSource,
    SnapshotStatus,
    SnapshotSummary,
)
from abb_rag.cards import load_catalog
from abb_rag.db import SessionDep
from abb_rag.embeddings import Embedder
from abb_rag.ingestion import (
    MAX_BODY_BYTES,
    Indexer,
    UploadError,
    checksum_of,
    decode_body,
    find_reusable,
    keep_export,
    new_dataset,
    parse_export,
)
from abb_rag.models import Dataset, Export

router = APIRouter(tags=["snapshots"])

UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "description": "A dataset export from `abb-scrape`, optionally with "
        "`Content-Encoding: gzip`.",
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
}


def get_indexer(request: Request) -> Indexer:
    indexer: Indexer | None = request.app.state.indexer
    if indexer is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Indexing is unavailable: OPENAI_API_KEY is not set for the RAG service.",
        )
    return indexer


IndexerDep = Annotated[Indexer, Depends(get_indexer)]


def get_embedder(request: Request) -> Embedder:
    """The embedder for questions; there is none without an OpenAI key."""
    embedder: Embedder | None = request.app.state.question_embedder
    if embedder is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Search and answers are unavailable: OPENAI_API_KEY is not set for the RAG service.",
        )
    return embedder


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


@router.get("/snapshots")
async def list_snapshots(session: SessionDep) -> SnapshotList:
    """All snapshots, newest first. The default for new chats is the latest published one."""
    rows = await session.execute(
        select(Dataset, Export.size_bytes)
        .join(Export, Export.dataset_id == Dataset.id, isouter=True)
        .order_by(Dataset.created_at.desc())
    )
    default = await default_dataset(session)
    return SnapshotList(
        snapshots=[summary(dataset, size) for dataset, size in rows],
        default_dataset_id=default.id if default else None,
    )


@router.post(
    "/snapshots",
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra=UPLOAD_BODY,
    responses={200: {"description": "The same file was already indexed or is indexing"}},
)
async def upload_snapshot(
    request: Request,
    response: Response,
    session: SessionDep,
    indexer: IndexerDep,
    reuse_only: bool = False,
) -> SnapshotSummary:
    """Validate an export and index it in the background. Poll the returned snapshot until
    it is `ready` or `failed`. Uploading the same file again returns the existing snapshot.
    With `reuse_only`, a file that has none is refused and nothing is indexed."""
    try:
        body = await read_body(request)
        data = await asyncio.to_thread(decode_body, body, request.headers.get("content-encoding"))
        checksum = await asyncio.to_thread(checksum_of, data)
        existing = await find_reusable(session, checksum, indexer.embedder)
        if existing:
            await keep_export(session, existing.id, data)  # one from before exports were kept
            await session.commit()
            response.status_code = status.HTTP_200_OK
            return summary(existing, await _export_size(session, existing.id))
        if reuse_only:
            raise UploadError(
                403, "This export is not indexed yet, and only an operator can index a new one."
            )
        export = await asyncio.to_thread(parse_export, data)
    except UploadError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    dataset = new_dataset(export, checksum, indexer.embedder)
    session.add(dataset)
    await session.flush()
    await keep_export(session, dataset.id, data)
    await session.commit()
    await session.refresh(dataset)
    indexer.start(dataset.id, export)
    return summary(dataset, len(data))


@router.get("/snapshots/{dataset_id}")
async def get_snapshot(dataset_id: UUID, session: SessionDep) -> SnapshotSummary:
    dataset = await session.get(Dataset, dataset_id, populate_existing=True)
    if dataset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such snapshot.")
    return summary(dataset, await _export_size(session, dataset_id))


@router.get("/snapshots/{dataset_id}/export", response_class=Response)
async def get_export(dataset_id: UUID, session: SessionDep) -> Response:
    """The export a snapshot was built from, byte for byte once unzipped."""
    export = await session.get(Export, dataset_id)
    if export is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This snapshot has no stored export.")
    return Response(
        export.gzip, media_type="application/json", headers={"Content-Encoding": "gzip"}
    )


async def _export_size(session: AsyncSession, dataset_id: UUID) -> int | None:
    return await session.scalar(select(Export.size_bytes).where(Export.dataset_id == dataset_id))


@router.get("/snapshots/{dataset_id}/cards")
async def list_cards(
    dataset_id: UUID, session: SessionDep, language: Literal["az", "en", "ru"] = "en"
) -> CardList:
    """The snapshot's personal cards, named as in `language`, for the comparison pickers."""
    if await session.get(Dataset, dataset_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such snapshot.")
    catalog = await load_catalog(session, dataset_id)
    return CardList(cards=[card.summary(language) for card in catalog.cards])


async def default_dataset(session: AsyncSession) -> Dataset | None:
    """The latest published ready snapshot: what new chats and unscoped searches use."""
    query = (
        select(Dataset)
        .where(Dataset.status == SnapshotStatus.READY, Dataset.published_at.is_not(None))
        .order_by(Dataset.published_at.desc())
        .limit(1)
    )
    return (await session.scalars(query)).first()


def summary(dataset: Dataset, export_bytes: int | None = None) -> SnapshotSummary:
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
        embedded_count=dataset.embedded_count,
        embedding_model=dataset.embedding_model,
        embedding_dimensions=dataset.embedding_dimensions,
        error=dataset.error,
        export_bytes=export_bytes,
    )


async def read_body(request: Request) -> bytes:
    """The request body, refused as soon as it passes the size limit."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise UploadError(413, f"Upload exceeds {MAX_BODY_BYTES // 1048576} MiB.")
        chunks.append(chunk)
    return b"".join(chunks)
