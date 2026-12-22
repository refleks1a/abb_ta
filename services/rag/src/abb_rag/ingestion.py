"""Build a snapshot from an uploaded export: decode, validate, chunk, embed, store, publish.

`accept_upload` runs in the request: it decodes the body, checks its size, validates it
against the export contract, and creates the snapshot row (or returns the existing one for
the same file). `index_snapshot` runs in the background and publishes the snapshot only
when every passage has its vector; on failure the snapshot is marked failed with a reason
and earlier ready snapshots stay the default.
"""

import asyncio
import gzip
import hashlib
import logging
import zlib
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Table, bindparam, func, insert, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_contracts.export import DatasetExport, Extraction
from abb_contracts.export import Page as ExportPage
from abb_contracts.export import ServicePoint as ExportPoint
from abb_contracts.snapshots import SnapshotSource, SnapshotStatus
from abb_rag import telemetry
from abb_rag.chunking import (
    CHUNKER_VERSION,
    Chunk,
    chunk_page,
    chunk_service_point,
    network_title,
)
from abb_rag.embeddings import Embedder, EmbeddingError, embed_all, embedding_key
from abb_rag.lexical import lexical_document
from abb_rag.models import Dataset, Export, Page, Passage, ServicePoint
from abb_rag.retention import retire_old

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024 * 1024  # compressed upload
MAX_EXPORT_BYTES = 256 * 1024 * 1024  # decoded JSON; a full ABB export is about 20 MiB
INSERT_BATCH = 500
PROGRESS_STEP = 1024  # inputs embedded and stored between progress updates
REUSE_BATCH = 1000


class UploadError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def decode_body(body: bytes, content_encoding: str | None) -> bytes:
    """The export JSON from a request body, gzip-decoded when the header says so. The
    decoded size is capped, so a small compressed body cannot expand without limit."""
    if len(body) > MAX_BODY_BYTES:
        raise UploadError(413, f"Upload exceeds {MAX_BODY_BYTES // 1048576} MiB.")
    encoding = (content_encoding or "identity").strip().lower()
    if encoding == "identity":
        if len(body) > MAX_EXPORT_BYTES:
            raise UploadError(413, f"Export exceeds {MAX_EXPORT_BYTES // 1048576} MiB.")
        return body
    if encoding != "gzip":
        raise UploadError(415, f"Unsupported Content-Encoding: {encoding}.")
    decoder = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        data = decoder.decompress(body, MAX_EXPORT_BYTES + 1)
    except zlib.error as exc:
        raise UploadError(400, "The body is not valid gzip.") from exc
    if len(data) > MAX_EXPORT_BYTES or decoder.unconsumed_tail:
        raise UploadError(413, f"Export exceeds {MAX_EXPORT_BYTES // 1048576} MiB decoded.")
    return data


def parse_export(data: bytes) -> DatasetExport:
    try:
        return DatasetExport.model_validate_json(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in error['loc'][:4])}: {error['msg']}"
            for error in exc.errors()[:5]
        )
        raise UploadError(422, f"Not an ABB dataset export: {problems}") from exc


def checksum_of(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


async def find_reusable(session: AsyncSession, checksum: str, embedder: Embedder) -> Dataset | None:
    """A snapshot of the same file and configuration that is ready or still indexing, so a
    repeated upload or a second click reuses it instead of indexing twice."""
    query = (
        select(Dataset)
        .where(
            Dataset.checksum == checksum,
            Dataset.chunker_version == CHUNKER_VERSION,
            Dataset.embedding_model == embedder.model,
            Dataset.embedding_dimensions == embedder.dimensions,
            Dataset.status.in_([SnapshotStatus.READY, SnapshotStatus.INDEXING]),
        )
        .order_by(Dataset.created_at.desc())
        .limit(1)
    )
    return (await session.scalars(query)).first()


async def keep_export(session: AsyncSession, dataset_id: UUID, data: bytes) -> None:
    """Store the export with its snapshot; once is enough."""
    packed = await asyncio.to_thread(gzip.compress, data, mtime=0)
    await session.execute(
        pg_insert(Export)
        .values(dataset_id=dataset_id, gzip=packed, size_bytes=len(data))
        .on_conflict_do_nothing()
    )


def new_dataset(
    export: DatasetExport,
    checksum: str,
    embedder: Embedder,
    source: SnapshotSource = SnapshotSource.UPLOAD,
) -> Dataset:
    return Dataset(
        id=uuid4(),
        status=SnapshotStatus.INDEXING,
        source=source,
        checksum=checksum,
        collected_at=export.crawl.finished_at,
        page_count=len(export.pages),
        passage_count=0,
        embedded_count=0,
        parser_version=export.scraper_version,
        chunker_version=CHUNKER_VERSION,
        embedding_model=embedder.model,
        embedding_dimensions=embedder.dimensions,
    )


async def index_snapshot(
    sessions: async_sessionmaker[AsyncSession],
    dataset_id: UUID,
    export: DatasetExport,
    embedder: Embedder,
) -> None:
    """Chunk, embed, store, and publish one snapshot. Never raises: failures are recorded."""
    try:
        with telemetry.scope("indexing", snapshot=str(dataset_id)):
            await _index(sessions, dataset_id, export, embedder)
        telemetry.INDEXING_RUNS.labels("ready").inc()
    except Exception as exc:  # recorded on the snapshot; the service keeps running
        log.exception("indexing snapshot %s failed", dataset_id)
        telemetry.INDEXING_RUNS.labels("failed").inc()
        reason = str(exc) if isinstance(exc, EmbeddingError) else type(exc).__name__
        async with sessions() as session, session.begin():
            await session.execute(
                update(Dataset)
                .where(Dataset.id == dataset_id)
                .values(status=SnapshotStatus.FAILED, error=f"Indexing failed: {reason}")
            )


async def fail_interrupted(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Snapshots left `indexing` by a restart can never finish; mark them failed."""
    async with sessions() as session, session.begin():
        result = await session.execute(
            update(Dataset)
            .where(Dataset.status == SnapshotStatus.INDEXING)
            .values(
                status=SnapshotStatus.FAILED,
                error="Indexing was interrupted by a service restart. Start it again.",
            )
        )
    return int(getattr(result, "rowcount", 0) or 0)


async def _index(
    sessions: async_sessionmaker[AsyncSession],
    dataset_id: UUID,
    export: DatasetExport,
    embedder: Embedder,
) -> None:
    """Store everything first, then fill in vectors batch by batch, so a run that fails
    halfway keeps the vectors it paid for and the next upload reuses them."""
    pages: list[tuple[UUID, ExportPage]] = [(uuid4(), page) for page in export.pages]
    by_url = {page.canonical_url: (page_id, page.title) for page_id, page in pages}
    rows: list[dict[str, Any]] = []
    for page_id, page in pages:
        rows.extend(_passage_row(dataset_id, page_id, None, chunk) for chunk in chunk_page(page))
    points: list[tuple[UUID, ExportPoint]] = []
    for point in export.service_points:
        if point.source_url not in by_url:  # the list page was not exported; cite its URL
            title = network_title(point.kind, point.language)
            stub = _stub_page(point.source_url, title, point.language, export.generated_at)
            pages.append((uuid4(), stub))
            by_url[point.source_url] = (pages[-1][0], stub.title)
        page_id, title = by_url[point.source_url]
        points.append((uuid4(), point))
        chunk = chunk_service_point(point, title)
        rows.append(_passage_row(dataset_id, page_id, points[-1][0], chunk))
    for row in rows:
        row["embedding_key"] = embedding_key(
            embedder.model, embedder.dimensions, row["embedding_input"]
        )

    with telemetry.scope("indexing.store", pages=len(pages), passages=len(rows)):
        async with sessions() as session, session.begin():
            page_rows = [_page_row(dataset_id, page_id, page) for page_id, page in pages]
            point_rows = [_point_row(dataset_id, point_id, point) for point_id, point in points]
            for table, values in ((Page, page_rows), (ServicePoint, point_rows), (Passage, rows)):
                for start in range(0, len(values), INSERT_BATCH):
                    await session.execute(insert(table), values[start : start + INSERT_BATCH])
            await session.execute(
                update(Passage)
                .where(Passage.dataset_id == dataset_id, Passage.page_id == Page.id)
                .values(lexical=lexical_document())
            )
            await session.execute(
                update(Dataset)
                .where(Dataset.id == dataset_id)
                .values(page_count=len(pages), passage_count=len(rows))
            )

    with telemetry.scope("indexing.reuse"):
        await _reuse(sessions, dataset_id)
    missing = await _missing(sessions, dataset_id)
    embedded = await _count_embedded(sessions, dataset_id)
    log.info(
        "snapshot %s: %d passages, %d have reused vectors, %d distinct inputs to embed",
        dataset_id,
        len(rows),
        embedded,
        len(missing),
    )
    with telemetry.scope("indexing.embed", inputs=len(missing)):
        for start in range(0, len(missing), PROGRESS_STEP):
            batch = missing[start : start + PROGRESS_STEP]
            vectors = await embed_all(embedder, [text for _, text in batch])
            async with sessions() as session, session.begin():
                await session.execute(
                    SET_VECTOR.where(PASSAGES.c.dataset_id == dataset_id),
                    [
                        {"key": key, "vector": vector}
                        for (key, _), vector in zip(batch, vectors, strict=True)
                    ],
                )
            embedded = await _count_embedded(sessions, dataset_id)
            log.info("snapshot %s: %d of %d passages embedded", dataset_id, embedded, len(rows))

    if embedded != len(rows):
        raise EmbeddingError(f"{len(rows) - embedded} passages have no vector")
    async with sessions() as session, session.begin():
        await session.execute(
            update(Dataset)
            .where(Dataset.id == dataset_id)
            .values(status=SnapshotStatus.READY, published_at=datetime.now(UTC))
        )
    log.info("snapshot %s published", dataset_id)


PASSAGES = cast(Table, Passage.__table__)
SET_VECTOR = (
    update(PASSAGES)
    .where(PASSAGES.c.embedding_key == bindparam("key"))
    .values(embedding=bindparam("vector"))
)


async def _reuse(sessions: async_sessionmaker[AsyncSession], dataset_id: UUID) -> None:
    """Copy vectors for this snapshot's inputs from earlier passages with the same key, in
    batches that use the key index. (A single UPDATE … FROM join planned badly against the
    freshly inserted, unanalyzed rows and ran for minutes.)"""
    async with sessions() as session:
        keys = list(
            (
                await session.scalars(
                    select(Passage.embedding_key).where(Passage.dataset_id == dataset_id).distinct()
                )
            ).all()
        )
    for start in range(0, len(keys), REUSE_BATCH):
        batch = keys[start : start + REUSE_BATCH]
        async with sessions() as session, session.begin():
            found = (
                await session.execute(
                    select(Passage.embedding_key, Passage.embedding)
                    .where(
                        Passage.embedding_key.in_(batch),
                        Passage.dataset_id != dataset_id,
                        Passage.embedding.is_not(None),
                    )
                    .ext(distinct_on(Passage.embedding_key))
                )
            ).all()
            if found:
                await session.execute(
                    SET_VECTOR.where(PASSAGES.c.dataset_id == dataset_id),
                    [{"key": key, "vector": vector} for key, vector in found],
                )


async def _missing(
    sessions: async_sessionmaker[AsyncSession], dataset_id: UUID
) -> list[tuple[str, str]]:
    """Distinct (key, input) pairs of this snapshot that still have no vector."""
    query = (
        select(Passage.embedding_key, Passage.embedding_input)
        .where(Passage.dataset_id == dataset_id, Passage.embedding.is_(None))
        .ext(distinct_on(Passage.embedding_key))
        .order_by(Passage.embedding_key)
    )
    async with sessions() as session:
        return [(key, value) for key, value in (await session.execute(query)).all()]


async def _count_embedded(sessions: async_sessionmaker[AsyncSession], dataset_id: UUID) -> int:
    async with sessions() as session, session.begin():
        count = await session.scalar(
            select(func.count())
            .select_from(Passage)
            .where(Passage.dataset_id == dataset_id, Passage.embedding.is_not(None))
        )
        await session.execute(
            update(Dataset).where(Dataset.id == dataset_id).values(embedded_count=count or 0)
        )
    return int(count or 0)


def _passage_row(
    dataset_id: UUID, page_id: UUID, point_id: UUID | None, chunk: Chunk
) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "dataset_id": dataset_id,
        "page_id": page_id,
        "service_point_id": point_id,
        "position": chunk.position,
        "block_start": chunk.block_start,
        "block_end": chunk.block_end,
        "heading_path": list(chunk.heading_path),
        "product_id": None,
        "passage_type": chunk.passage_type.value,
        "display_text": chunk.text,
        "embedding_input": chunk.embedding_input,
    }


def _page_row(dataset_id: UUID, page_id: UUID, page: ExportPage) -> dict[str, Any]:
    return {
        "id": page_id,
        "dataset_id": dataset_id,
        "url": page.url,
        "canonical_url": page.canonical_url,
        "title": page.title,
        "language": page.language,
        "collected_at": page.collected_at,
        "content_hash": page.content_hash,
        "blocks": [block.model_dump(mode="json", exclude_none=True) for block in page.blocks],
    }


def _point_row(dataset_id: UUID, point_id: UUID, point: ExportPoint) -> dict[str, Any]:
    return {
        "id": point_id,
        "dataset_id": dataset_id,
        "point_id": point.id,
        "kind": point.kind.value,
        "language": point.language,
        "name": point.name,
        "address": point.address,
        "latitude": point.latitude,
        "longitude": point.longitude,
        "opening_hours": point.opening_hours,
        "phones": point.phones,
        "emails": point.emails,
        "metro_stations": point.metro_stations,
        "features": point.features,
        "branch_code": point.branch_code,
        "source_url": point.source_url,
    }


def _stub_page(url: str, title: str, language: str, collected_at: datetime) -> ExportPage:
    return ExportPage(
        url=url,
        canonical_url=url,
        title=title,
        language=language,
        collected_at=collected_at,
        content_hash="sha256:none",
        extraction=Extraction.HTML,
        blocks=[],
    )


class Indexer:
    """Runs indexing in the background, one snapshot at a time, and keeps task references
    so they are not garbage-collected mid-run."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        keep_snapshots: int | None = None,
    ) -> None:
        self.sessions = sessions
        self.embedder = embedder
        self.keep_snapshots = keep_snapshots
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self, dataset_id: UUID, export: DatasetExport) -> None:
        task = asyncio.create_task(self._run(dataset_id, export), name=f"index {dataset_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, dataset_id: UUID, export: DatasetExport) -> None:
        async with self._lock:
            await index_snapshot(self.sessions, dataset_id, export, self.embedder)
            if self.keep_snapshots:
                try:
                    await retire_old(self.sessions, self.keep_snapshots)
                except Exception:  # the new snapshot is in use; the next one tries again
                    log.exception("could not retire old snapshots")

    async def wait(self) -> None:
        """Wait for running and queued indexing (tests use this)."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
