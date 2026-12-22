"""The refresh worker reports while it crawls, stops when told to, and never dies of a crawl."""

import asyncio
import gzip
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from abb_contracts.export import CrawlReport, CrawlSummary, DatasetExport
from abb_contracts.refresh import CrawlStep
from abb_scraper.worker import WorkerConfig, run

NOW = datetime(2026, 12, 22, tzinfo=UTC)
JOB_ID = str(uuid4())
CONFIG = WorkerConfig(rag_url="http://rag", once=True, report_seconds=0.01, poll_seconds=0.01)
Count = Callable[[CrawlStep, int, int], None]


def _job(stage: str = "crawling") -> dict[str, Any]:
    return {
        "job_id": JOB_ID,
        "stage": stage,
        "step": None,
        "done": 0,
        "total": 0,
        "created_at": NOW.isoformat(),
        "finished_at": None,
        "dataset_id": None,
        "error": None,
    }


class Rag:
    """The RAG service's side: hands out one job and records what the worker sends."""

    def __init__(
        self, *, stop: bool = False, down: int = 0, waiting: bool = True, busy: int = 0
    ) -> None:
        self.stop, self.down, self.waiting = stop, down, waiting
        self.busy = busy  # how many handovers fail first, in turn by no answer and by a 503
        self.progress: list[dict[str, Any]] = []
        self.failures: list[str] = []
        self.exports: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "claim":
            return httpx.Response(200, json={"job": _job() if self.waiting else None})
        if name == "progress":
            if self.down > 0:
                self.down -= 1
                raise httpx.ConnectError("restarting", request=request)
            self.progress.append(json.loads(request.content))
            return httpx.Response(409 if self.stop else 200, json=_job())
        if name == "failure":
            self.failures.append(json.loads(request.content)["error"])
        if name == "export":
            assert request.headers["content-encoding"] == "gzip"
            if self.busy > 0:
                self.busy -= 1
                if self.busy % 2:
                    raise httpx.ConnectError("restarting", request=request)
                return httpx.Response(503)
            self.exports.append(json.loads(gzip.decompress(request.content)))
        return httpx.Response(200, json=_job())


def _export() -> tuple[DatasetExport, CrawlReport]:
    summary = CrawlSummary.of(NOW, NOW, [], [])
    export = DatasetExport(
        source="https://abb-bank.az",
        scraper_version="test",
        generated_at=NOW,
        pages=[],
        service_points=[],
        crawl=summary,
    )
    return export, CrawlReport(summary=summary, urls=[], empty_component_pages={})


async def _run(rag: Rag, collect: Any) -> None:
    await asyncio.wait_for(run(CONFIG, collect, httpx.MockTransport(rag)), 5)


async def test_a_crawl_is_reported_and_handed_over() -> None:
    async def collect(count: Count) -> tuple[DatasetExport, CrawlReport]:
        for done in range(1, 6):
            count(CrawlStep.PAGES, done, 5)
            await asyncio.sleep(0.02)
        return _export()

    rag = Rag(down=2)  # the service restarts meanwhile, which the crawl survives
    await _run(rag, collect)
    assert rag.progress[-1] == {"step": "pages", "done": 5, "total": 5}
    assert [export["source"] for export in rag.exports] == ["https://abb-bank.az"]
    assert rag.failures == []


async def test_a_failed_crawl_is_reported_with_its_reason() -> None:
    async def collect(count: Count) -> tuple[DatasetExport, CrawlReport]:
        raise httpx.HTTPStatusError(
            "403 for sitemap", request=httpx.Request("GET", "x"), response=httpx.Response(403)
        )

    rag = Rag()
    await _run(rag, collect)
    assert rag.failures == ["The crawl failed: HTTPStatusError: 403 for sitemap"]
    assert rag.exports == []


async def _collected(count: Count) -> tuple[DatasetExport, CrawlReport]:
    return _export()


async def test_a_restart_during_the_handover_does_not_cost_the_crawl() -> None:
    rag = Rag(busy=4)
    await _run(rag, _collected)
    assert (len(rag.exports), rag.failures) == (1, [])


async def test_a_service_that_stays_down_fails_the_refresh() -> None:
    rag = Rag(busy=1000)
    await _run(rag, _collected)
    assert rag.exports == []
    [reason] = rag.failures
    assert reason.startswith("The crawl failed: ")


async def test_a_refresh_given_up_on_stops_the_crawl() -> None:
    stopped = asyncio.Event()

    async def collect(count: Count) -> tuple[DatasetExport, CrawlReport]:
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()
        return _export()

    rag = Rag(stop=True)
    await _run(rag, collect)
    assert stopped.is_set()
    assert (rag.exports, rag.failures) == ([], [])


async def test_without_work_or_without_a_service_it_waits() -> None:
    async def collect(count: Count) -> tuple[DatasetExport, CrawlReport]:
        raise AssertionError("nothing to crawl")

    await _run(Rag(waiting=False), collect)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("not up yet", request=request)

    with pytest.raises(httpx.ConnectError):  # a job must not look successful then
        await asyncio.wait_for(run(CONFIG, collect, httpx.MockTransport(down)), 5)


async def test_a_job_waits_for_a_service_that_is_waking_up() -> None:
    rag, asleep = Rag(), 3

    def waking(request: httpx.Request) -> httpx.Response:
        nonlocal asleep
        if asleep:
            asleep -= 1
            return httpx.Response(503)
        return rag(request)

    await asyncio.wait_for(run(CONFIG, _collected, httpx.MockTransport(waking)), 5)
    assert len(rag.exports) == 1


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REFRESH_RAG_URL", "http://rag:8001")
    monkeypatch.setenv("REFRESH_LIMIT", "")  # as Compose passes an unset variable
    config = WorkerConfig.from_env()
    assert (config.rag_url, config.limit, config.once) == ("http://rag:8001", None, False)
