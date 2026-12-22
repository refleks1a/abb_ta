"""The refresh worker: waits for "Refresh from ABB", crawls the site, hands over the export.

    REFRESH_RAG_URL=http://127.0.0.1:8001 uv run abb-refresh

It asks the RAG service for work and reports to it; it has no access to the database. While
it crawls it reports every few seconds, which also shows that it is alive. When the RAG
service answers that the refresh is no longer running, the crawl stops.
"""

import asyncio
import gzip
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from abb_contracts.export import CrawlReport, DatasetExport
from abb_contracts.google_identity import ServiceIdentity
from abb_contracts.refresh import (
    CrawlFailure,
    CrawlProgress,
    CrawlStep,
    RefreshJob,
    RefreshStatus,
)
from abb_scraper.crawl import CrawlConfig, crawl
from abb_scraper.documents import DocumentConfig

log = logging.getLogger("abb_scraper.worker")

CLAIM_TRIES = 12  # for a job: a minute for a sleeping RAG service to wake up
HANDOVER_TRIES = 20  # with the pauses between them, close to the two minutes a job may be silent

type Crawl = Callable[
    [Callable[[CrawlStep, int, int], None]], Awaitable[tuple[DatasetExport, CrawlReport]]
]


class StoppedError(Exception):
    """The refresh was given up on while the crawl was running."""


@dataclass(frozen=True)
class WorkerConfig:
    rag_url: str
    cache_dir: Path = Path("data/cache/documents")
    limit: int | None = None
    once: bool = False
    identity: bool = False  # send a Google identity token, as the RAG service is private there
    poll_seconds: float = 5
    report_seconds: float = 5

    @classmethod
    def from_env(cls) -> "WorkerConfig":
        return cls(
            rag_url=os.environ["REFRESH_RAG_URL"],
            cache_dir=Path(os.environ.get("REFRESH_CACHE_DIR") or cls.cache_dir),
            limit=int(os.environ.get("REFRESH_LIMIT") or 0) or None,
            once=os.environ.get("REFRESH_ONCE") == "1",
            identity=os.environ.get("REFRESH_IDENTITY") == "1",
        )

    def crawl(self) -> Crawl:
        config = replace(
            CrawlConfig(), limit=self.limit, documents=DocumentConfig(cache_dir=self.cache_dir)
        )
        return lambda count: crawl(config, progress=log.info, count=count)


async def run(
    config: WorkerConfig, collect: Crawl, transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Work on refreshes as they come, or on at most one with `once` (a Cloud Run job)."""
    async with httpx.AsyncClient(
        base_url=config.rag_url,
        transport=transport,
        timeout=httpx.Timeout(10, read=120),
        auth=ServiceIdentity(config.rag_url) if config.identity else None,
    ) as rag:
        unanswered = 0
        while True:
            try:
                response = await rag.post("/v1/refresh/claim")
                response.raise_for_status()
            except httpx.HTTPError as exc:  # restarting, or not up yet: ask again later
                unanswered += 1
                log.info("the RAG service is not answering: %s", type(exc).__name__)
                if config.once and unanswered >= CLAIM_TRIES:
                    raise  # a job that ends in an error shows as failed
                await asyncio.sleep(config.poll_seconds)
                continue
            unanswered = 0
            job = RefreshStatus.model_validate_json(response.content).job
            if job is not None:
                await work(rag, job, config, collect)
            if config.once:
                return
            if job is None:
                await asyncio.sleep(config.poll_seconds)


async def work(
    rag: httpx.AsyncClient, job: RefreshJob, config: WorkerConfig, collect: Crawl
) -> None:
    """One refresh, from crawl to handover. A failure is reported, never raised."""
    path = f"/v1/refresh/{job.job_id}"
    now = CrawlProgress(step=CrawlStep.RUNTIME)

    def count(step: CrawlStep, done: int, total: int) -> None:
        nonlocal now
        now = CrawlProgress(step=step, done=done, total=total)

    async def report() -> None:
        while True:
            try:
                response = await rag.post(f"{path}/progress", json=now.model_dump(mode="json"))
            except httpx.HTTPError:
                pass  # the RAG service may be restarting; it waits two minutes for us
            else:
                if response.status_code == 409:
                    raise StoppedError
            await asyncio.sleep(config.report_seconds)

    log.info("refresh %s: crawling", job.job_id)
    reporting = asyncio.create_task(report())
    crawling = asyncio.ensure_future(collect(count))
    try:
        await asyncio.wait({reporting, crawling}, return_when=asyncio.FIRST_COMPLETED)
        if reporting.done():
            reporting.result()  # raises why reporting ended
        export, _ = await crawling
        body = await asyncio.to_thread(
            lambda: gzip.compress(export.model_dump_json(exclude_none=True).encode())
        )
        headers = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
        response = await _hand_over(rag, f"{path}/export", body, headers, config)
        if response.is_server_error:
            raise RuntimeError(f"the RAG service answered {response.status_code}")
        if response.is_error:
            log.warning("refresh %s: export refused: %s", job.job_id, response.text[:300])
        else:
            log.info("refresh %s: handed over %d pages", job.job_id, len(export.pages))
    except StoppedError:
        log.warning("refresh %s is no longer wanted; stopped", job.job_id)
    except Exception as exc:
        log.exception("refresh %s failed", job.job_id)
        reason = CrawlFailure(error=f"The crawl failed: {type(exc).__name__}: {exc}"[:500])
        try:
            await rag.post(f"{path}/failure", json=reason.model_dump())
        except httpx.HTTPError:
            log.warning("could not report the failure; it will be noticed by the silence")
    finally:
        for task in (reporting, crawling):
            task.cancel()
        await asyncio.gather(reporting, crawling, return_exceptions=True)


async def _hand_over(
    rag: httpx.AsyncClient, path: str, body: bytes, headers: dict[str, str], config: WorkerConfig
) -> httpx.Response:
    """Send the export, again if need be: a service that restarts at this moment must not cost
    a crawl of an hour. A second copy is harmless, as only a running crawl can be handed over."""
    for _ in range(HANDOVER_TRIES - 1):
        try:
            response = await rag.post(path, content=body, headers=headers)
            if not response.is_server_error:
                return response
            problem = str(response.status_code)
        except httpx.HTTPError as exc:
            problem = type(exc).__name__
        log.warning("handing over failed (%s); trying again", problem)
        await asyncio.sleep(config.report_seconds)
    return await rag.post(path, content=body, headers=headers)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per page otherwise
    config = WorkerConfig.from_env()
    asyncio.run(run(config, config.crawl()))


if __name__ == "__main__":
    main()
