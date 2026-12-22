"""Snapshots and search, owned by the RAG service. The API validates and forwards."""

import logging
from collections.abc import Awaitable
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response, status

from abb_api.identity import IdentityDep, OperatorDep
from abb_api.limits import FileLimit, QuestionLimit
from abb_api.rag_client import RagClientDep, RagRejectedError, RagUnavailableError
from abb_contracts.refresh import RefreshJob, RefreshStatus
from abb_contracts.snapshots import (
    CardList,
    SearchRequest,
    SearchResponse,
    SnapshotList,
    SnapshotSummary,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["snapshots"])

MAX_UPLOAD_BYTES = 64 * 1024 * 1024
UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "description": "A dataset export from `abb-scrape`. Send it gzip-compressed with "
        "`Content-Encoding: gzip`; the browser keeps the same bytes in local storage.",
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
}


@router.get("/snapshots")
async def list_snapshots(rag: RagClientDep) -> SnapshotList:
    """Snapshots the browser can pin a new conversation to. Owned by the RAG service."""
    return await forward(rag.list_snapshots())


@router.post(
    "/snapshots",
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra=UPLOAD_BODY,
    responses={200: {"description": "The same file was already indexed or is indexing"}},
)
async def upload_snapshot(
    request: Request,
    response: Response,
    rag: RagClientDep,
    identity: IdentityDep,
    _: FileLimit,
) -> SnapshotSummary:
    """Index an uploaded export. Poll `GET /api/snapshots/{dataset_id}` until it is ready.
    Anyone can upload an export that is already indexed; with accounts, only an operator can
    index a new one, because that costs embeddings."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"Upload exceeds {MAX_UPLOAD_BYTES // 1048576} MiB.",
            )
    code, snapshot = await forward(
        rag.upload(
            bytes(body), request.headers.get("content-encoding"), reuse_only=not identity.operator
        )
    )
    response.status_code = code
    return snapshot


@router.get("/snapshots/{dataset_id}")
async def get_snapshot(dataset_id: UUID, rag: RagClientDep) -> SnapshotSummary:
    """One snapshot, with indexing progress while it is being built."""
    return await forward(rag.get_snapshot(dataset_id))


@router.get("/snapshots/{dataset_id}/export", response_class=Response)
async def get_export(dataset_id: UUID, rag: RagClientDep, _: FileLimit) -> Response:
    """The export a snapshot was built from, for a browser that does not have it yet. The
    chat opens on a dataset in the browser, so this is how it moves to newer data."""
    snapshot = await forward(rag.get_snapshot(dataset_id))
    packed = await forward(rag.export(dataset_id))
    collected = snapshot.collected_at or snapshot.created_at
    name = f"abb-{collected:%Y-%m-%d}.json"
    return Response(
        packed,
        media_type="application/json",
        headers={
            "Content-Encoding": "gzip",
            "Content-Disposition": f'attachment; filename="{name}"',
        },
    )


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def start_refresh(response: Response, rag: RagClientDep, _: OperatorDep) -> RefreshJob:
    """Collect the bank's site again in the background, for 25 minutes to an hour or more.
    When one is already running, that one is returned (200). Operators only, as it costs
    embeddings."""
    code, job = await forward(rag.start_refresh())
    response.status_code = code
    return job


@router.get("/refresh")
async def refresh_status(rag: RagClientDep, _: OperatorDep) -> RefreshStatus:
    """The refresh that is running, or the last one."""
    return await forward(rag.refresh_status())


@router.get("/snapshots/{dataset_id}/cards")
async def list_cards(
    dataset_id: UUID, rag: RagClientDep, language: Literal["az", "en", "ru"] = "en"
) -> CardList:
    """The personal cards a snapshot describes, for the comparison pickers."""
    return await forward(rag.list_cards(dataset_id, language))


@router.post("/search")
async def search(body: SearchRequest, rag: RagClientDep, _: QuestionLimit) -> SearchResponse:
    """Passage search over a snapshot (the default one when none is given): hybrid by
    default, or dense only with `mode: dense`."""
    return await forward(rag.search(body))


async def forward[T](call: Awaitable[T]) -> T:
    """Await a RAG call; a refusal keeps its status and reason, an outage becomes 502."""
    try:
        return await call
    except RagRejectedError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except RagUnavailableError as exc:
        log.warning("RAG service unavailable", extra={"fields": {"error": str(exc)}})
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The RAG service is unavailable.") from exc
