"""Refresh from ABB: start one and follow it (the API), and work on it (the crawler)."""

import asyncio
import logging
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status

from abb_contracts.google_identity import access_token
from abb_contracts.refresh import (
    CrawlFailure,
    CrawlProgress,
    RefreshJob,
    RefreshStage,
    RefreshStatus,
)
from abb_contracts.snapshots import SnapshotSource
from abb_rag import refresh
from abb_rag.db import SessionDep
from abb_rag.ingestion import (
    UploadError,
    checksum_of,
    decode_body,
    keep_export,
    new_dataset,
    parse_export,
)
from abb_rag.models import Refresh
from abb_rag.routes.snapshots import IndexerDep, default_dataset, read_body

log = logging.getLogger(__name__)

router = APIRouter(tags=["refresh"], prefix="/refresh")

STOP = "This refresh is no longer running; stop."


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_refresh(
    session: SessionDep, request: Request, response: Response, _: IndexerDep
) -> RefreshJob:
    """Start a refresh, or return the one that is running (200)."""
    job, new = await refresh.start(session)
    if not new:
        response.status_code = status.HTTP_200_OK
        return refresh.as_job(job)
    cloud_job: str | None = request.app.state.settings.refresh_job
    if cloud_job:
        try:
            await run_job(cloud_job)
        except httpx.HTTPError as exc:
            log.warning("could not start %s: %s", cloud_job, exc)
            await refresh.fail(session, job, "The refresh job could not be started.")
    return refresh.as_job(job)


async def run_job(name: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Start a Cloud Run job. It asks for work like any worker, does it, and ends."""
    token = await access_token(transport)
    async with httpx.AsyncClient(transport=transport, timeout=15) as http:
        response = await http.post(
            f"https://run.googleapis.com/v2/{name}:run",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        response.raise_for_status()


@router.get("")
async def refresh_status(session: SessionDep) -> RefreshStatus:
    job = await refresh.latest(session)
    return RefreshStatus(job=refresh.as_job(job) if job else None)


@router.post("/claim")
async def claim(session: SessionDep) -> RefreshStatus:
    """The worker asks for work; `job` is null when there is none."""
    job = await refresh.claim(session)
    return RefreshStatus(job=refresh.as_job(job) if job else None)


async def _crawling(session: SessionDep, job_id: UUID) -> Refresh:
    job = await refresh.crawling(session, job_id)
    if job is None:
        raise HTTPException(status.HTTP_409_CONFLICT, STOP)
    return job


@router.post("/{job_id}/progress")
async def progress(job_id: UUID, body: CrawlProgress, session: SessionDep) -> RefreshJob:
    job = await _crawling(session, job_id)
    await refresh.report(session, job, body)
    return refresh.as_job(job)


@router.post("/{job_id}/failure")
async def failure(job_id: UUID, body: CrawlFailure, session: SessionDep) -> RefreshJob:
    job = await _crawling(session, job_id)
    await refresh.fail(session, job, body.error)
    return refresh.as_job(job)


@router.post("/{job_id}/export", status_code=status.HTTP_202_ACCEPTED)
async def export(
    job_id: UUID, request: Request, session: SessionDep, indexer: IndexerDep
) -> RefreshJob:
    """The finished crawl. It is indexed like an upload and becomes the default when ready. An
    export that is broken or far too small fails the refresh instead."""
    job = await _crawling(session, job_id)
    try:
        body = await read_body(request)
        data = await asyncio.to_thread(decode_body, body, request.headers.get("content-encoding"))
        crawled = await asyncio.to_thread(parse_export, data)
        checksum = await asyncio.to_thread(checksum_of, data)
    except UploadError as exc:
        await refresh.fail(session, job, f"The crawl's export was refused: {exc}"[:500])
        raise HTTPException(exc.status_code, str(exc)) from exc
    share: float = request.app.state.settings.refresh_min_share
    reason = await refresh.too_small(session, crawled, await default_dataset(session), share)
    if reason:
        await refresh.fail(session, job, reason)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, reason)
    dataset = new_dataset(crawled, checksum, indexer.embedder, SnapshotSource.REFRESH)
    session.add(dataset)
    await session.flush()
    await keep_export(session, dataset.id, data)
    job.stage, job.step, job.dataset_id = RefreshStage.INDEXING, None, dataset.id
    job.done, job.total = 0, 0
    await session.commit()
    indexer.start(dataset.id, crawled)
    return refresh.as_job(job)
