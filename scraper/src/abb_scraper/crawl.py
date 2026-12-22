"""Crawl abb-bank.az from its sitemap and build a dataset export with a complete crawl report.

Every discovered URL gets exactly one report entry: extracted, skipped (with the reason), or
failed (with the HTTP status or error). Coverage claims come from this report.

The site answers plain HTTP clients with 403 but serves browsers normally, so requests carry
browser-like headers; concurrency and per-request delay are kept low and `robots.txt`
rules are honoured (DECISION_LOG.md, 2026-12-20).

Order: runtime sources first (so pages can render the widgets they fill), then the pages,
then the documents those pages link, then service points from the runtime data.
"""

import asyncio
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urljoin, urlparse

import httpx

from abb_contracts.export import (
    CrawlReport,
    CrawlSummary,
    DatasetExport,
    Page,
    UrlOutcome,
    UrlReport,
)
from abb_contracts.refresh import CrawlStep
from abb_scraper import __version__
from abb_scraper.documents import DocumentConfig, extract_documents
from abb_scraper.page import ParseFailure, language_of, parse_page
from abb_scraper.runtime import RuntimeData, fetch_runtime
from abb_scraper.service_points import service_points

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "az,en;q=0.8,ru;q=0.6",
}
OUT_OF_SCOPE: tuple[tuple[str, str], ...] = (
    (r"/satinalmalar/musabiqelerin-elani/", "out of scope: procurement tender notice"),
)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class CrawlConfig:
    base_url: str = "https://abb-bank.az"
    languages: frozenset[str] = frozenset({"az", "en", "ru"})
    concurrency: int = 3
    delay_seconds: float = 0.5
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    limit: int | None = None
    include: tuple[str, ...] = ()
    out_of_scope: tuple[tuple[str, str], ...] = OUT_OF_SCOPE
    runtime: bool = True
    documents: DocumentConfig | None = field(default_factory=DocumentConfig)


class RobotsRules:
    """`Disallow` rules for `User-agent: *`, with the `*` and `$` wildcards ABB uses.

    The standard library parser ignores wildcards, which would let `/*.php` through.
    """

    def __init__(self, text: str) -> None:
        self._patterns: list[re.Pattern[str]] = []
        applies = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            if key.lower() == "user-agent":
                applies = value == "*"
            elif key.lower() == "disallow" and applies and value:
                anchored = value.endswith("$")
                body = re.escape(value.rstrip("$")).replace(r"\*", ".*")
                self._patterns.append(re.compile("^" + body + ("$" if anchored else "")))

    def allows(self, url: str) -> bool:
        path = urlparse(url).path or "/"
        return not any(pattern.match(path) for pattern in self._patterns)


@dataclass
class _State:
    reports: dict[str, UrlReport] = field(default_factory=dict)
    pages: dict[str, Page] = field(default_factory=dict)
    runtime: RuntimeData = field(default_factory=RuntimeData)
    empty_components: Counter[str] = field(default_factory=Counter)
    empty_pages: dict[str, list[str]] = field(default_factory=dict)
    done: int = 0


def parse_sitemap(xml: str) -> list[str]:
    seen: dict[str, None] = {}
    for match in re.finditer(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        seen.setdefault(match.group(1).replace("&amp;", "&"), None)
    return list(seen)


def classify(url: str, config: CrawlConfig, robots: RobotsRules) -> str | None:
    """The reason to skip a URL without fetching it, or None to fetch it."""
    if urlparse(url).netloc != urlparse(config.base_url).netloc:
        return "external host"
    if language_of(url) not in config.languages:
        return "language not selected"
    if not robots.allows(url):
        return "disallowed by robots.txt"
    for pattern, reason in config.out_of_scope:
        if re.search(pattern, url):
            return reason
    return None


async def crawl(
    config: CrawlConfig,
    urls: Iterable[str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    progress: Callable[[str], None] | None = None,
    count: Callable[[CrawlStep, int, int], None] | None = None,
) -> tuple[DatasetExport, CrawlReport]:
    """Crawl the sitemap (or the given URLs). Returns the export and the per-URL report.
    `progress` gets lines to print; `count` gets every step as (step, done, total)."""
    started = datetime.now(UTC)
    log = progress or (lambda message: print(message, file=sys.stderr))
    async with httpx.AsyncClient(
        headers=BROWSER_HEADERS,
        follow_redirects=True,
        timeout=config.timeout_seconds,
        transport=transport,
    ) as client:
        robots = RobotsRules(await _text_or_empty(client, urljoin(config.base_url, "/robots.txt")))
        if urls is None:
            sitemap = await client.get(urljoin(config.base_url, "/sitemap.xml"))
            sitemap.raise_for_status()
            discovered = parse_sitemap(sitemap.text)
            seeds = [urljoin(config.base_url, "/sitemap.xml")]
        else:
            discovered = list(dict.fromkeys(urls))
            seeds = discovered

        state = _State()
        languages: list[str] = [lang for lang in ("az", "en", "ru") if lang in config.languages]
        if config.runtime:
            state.runtime, runtime_reports = await fetch_runtime(
                client, config.base_url, config.languages, config.delay_seconds, log
            )
            state.reports.update((report.url, report) for report in runtime_reports)
        queue: asyncio.Queue[str] = asyncio.Queue()
        for url in discovered:
            reason = classify(url, config, robots)
            if reason is None and config.include:
                reason = None if any(re.search(p, url) for p in config.include) else "not included"
            if reason is None and config.limit is not None and queue.qsize() >= config.limit:
                reason = "beyond --limit"
            if reason is None:
                queue.put_nowait(url)
            else:
                state.reports[url] = UrlReport(url=url, outcome=UrlOutcome.SKIPPED, reason=reason)

        total = queue.qsize()
        skipped = sum(1 for url in discovered if url in state.reports)
        log(f"{len(discovered)} URLs discovered, {total} to fetch, {skipped} skipped")
        counted = count or (lambda step, done, total: None)
        counted(CrawlStep.PAGES, 0, total)
        workers = [
            asyncio.create_task(_worker(client, queue, state, config, total, log, counted))
            for _ in range(max(1, config.concurrency))
        ]
        await queue.join()
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

        if config.documents is not None:
            documents, document_reports = await extract_documents(
                client,
                list(state.pages.values()),
                config.documents,
                log,
                lambda done, total: counted(CrawlStep.DOCUMENTS, done, total),
            )
            state.pages.update((document.url, document) for document in documents)
            state.reports.update((report.url, report) for report in document_reports)

    _drop_duplicates(state)
    finished = datetime.now(UTC)
    entries = [state.reports[url] for url in sorted(state.reports)]
    summary = CrawlSummary.of(started, finished, seeds, entries, dict(state.empty_components))
    export = DatasetExport(
        source=config.base_url,
        scraper_version=__version__,
        generated_at=finished,
        pages=[state.pages[url] for url in sorted(state.pages)],
        service_points=service_points(state.runtime, config.base_url, languages),
        crawl=summary,
    )
    return export, CrawlReport(
        summary=summary, urls=entries, empty_component_pages=dict(sorted(state.empty_pages.items()))
    )


async def _worker(
    client: httpx.AsyncClient,
    queue: asyncio.Queue[str],
    state: _State,
    config: CrawlConfig,
    total: int,
    log: Callable[[str], None],
    count: Callable[[CrawlStep, int, int], None],
) -> None:
    while True:
        url = await queue.get()
        try:
            state.reports[url] = await _process(client, url, state, config)
        except Exception as exc:  # one bad page must not stop the crawl
            state.reports[url] = UrlReport(
                url=url,
                outcome=UrlOutcome.FAILED,
                reason=f"unexpected {type(exc).__name__}",
                detail=str(exc)[:300],
            )
        finally:
            state.done += 1
            count(CrawlStep.PAGES, state.done, total)
            if state.done % 100 == 0 or state.done == total:
                log(f"  {state.done}/{total} fetched")
            queue.task_done()
            await asyncio.sleep(config.delay_seconds)


async def _process(
    client: httpx.AsyncClient, url: str, state: _State, config: CrawlConfig
) -> UrlReport:
    response, error = await _fetch(client, url, config)
    if response is None:
        return UrlReport(url=url, outcome=UrlOutcome.FAILED, reason="network error", detail=error)
    if response.status_code != 200:
        return UrlReport(
            url=url,
            outcome=UrlOutcome.FAILED,
            http_status=response.status_code,
            reason=f"HTTP {response.status_code}",
        )
    if "html" not in response.headers.get("content-type", ""):
        return UrlReport(url=url, outcome=UrlOutcome.SKIPPED, http_status=200, reason="not HTML")
    final_url = str(response.url)
    census: Counter[str] = Counter()
    runtime = state.runtime if config.runtime else None
    result = await asyncio.to_thread(
        parse_page, final_url, response.text, datetime.now(UTC), runtime, census
    )
    state.empty_components.update(census)  # merged here, on the event loop, not in threads
    for name in census:
        examples = state.empty_pages.setdefault(name, [])
        if len(examples) < 5:
            examples.append(url)
    if isinstance(result, ParseFailure):
        return UrlReport(url=url, outcome=UrlOutcome.SKIPPED, http_status=200, reason=result.reason)
    state.pages[url] = result
    if final_url.rstrip("/") != url.rstrip("/"):
        return UrlReport(
            url=url,
            outcome=UrlOutcome.EXTRACTED,
            http_status=200,
            reason="redirected",
            detail=final_url,
        )
    return UrlReport(url=url, outcome=UrlOutcome.EXTRACTED, http_status=200)


async def _fetch(
    client: httpx.AsyncClient, url: str, config: CrawlConfig
) -> tuple[httpx.Response | None, str | None]:
    error: str | None = None
    for attempt in range(config.max_attempts):
        if attempt:
            await asyncio.sleep(min(2**attempt, 30))
        try:
            response = await client.get(url)
        except httpx.TransportError as exc:
            error = f"{type(exc).__name__}: {exc}"[:300]
            continue
        if response.status_code in RETRY_STATUSES and attempt + 1 < config.max_attempts:
            continue
        return response, None
    return None, error


def _drop_duplicates(state: _State) -> None:
    """Keep one page per (language, content); report the others as duplicates.

    The page served at its own canonical URL wins; otherwise the shortest URL does.
    """

    def preference(url: str) -> tuple[bool, int, str]:
        canonical = state.pages[url].canonical_url.rstrip("/")
        return (url.rstrip("/") != canonical, len(url), url)

    kept: dict[tuple[str, str], str] = {}
    for url in sorted(state.pages, key=preference):
        page = state.pages[url]
        key = (page.language, page.content_hash)
        if key in kept:
            del state.pages[url]
            state.reports[url] = UrlReport(
                url=url,
                outcome=UrlOutcome.SKIPPED,
                http_status=200,
                reason="duplicate content",
                detail=kept[key],
            )
        else:
            kept[key] = url


async def _text_or_empty(client: httpx.AsyncClient, url: str) -> str:
    try:
        response = await client.get(url)
    except httpx.TransportError:
        return ""
    return response.text if response.status_code == 200 else ""
