import gzip
from collections import Counter
from pathlib import Path

import httpx
import pytest

from abb_contracts.export import UrlOutcome
from abb_scraper.crawl import BROWSER_HEADERS, CrawlConfig, RobotsRules, crawl

FIXTURES = Path(__file__).parent / "fixtures"
CARD_HTML = gzip.decompress((FIXTURES / "card-credit.html.gz").read_bytes())
BASE = "https://abb-bank.az"
CARD = f"{BASE}/ferdi/kartlar/kredit-kartlari/tamkart-visa-classic"
CARD_COPY = f"{BASE}/ferdi/butun-kartlar/tamkart-visa-classic"  # same entry, other path
TENDER = f"{BASE}/haqqimizda/satinalmalar/musabiqelerin-elani/atm-tender-180124"
BLOCKED = f"{BASE}/ferdi/bloklanmis"
SCRIPT = f"{BASE}/cgi-bin/form.php"
RUSSIAN = f"{BASE}/ru/ferdi/kartlar"

ROBOTS = (  # abb-bank.az/robots.txt on 2026-12-20
    "User-agent: ia_archiver\nDisallow: /\n\n"
    "User-agent: *\nDisallow:\nDisallow: /cgi-bin/\nDisallow: /*.php\n"
)


def test_robots_rules_support_wildcards_and_ignore_other_agents() -> None:
    rules = RobotsRules(ROBOTS)
    assert rules.allows(CARD)
    assert not rules.allows(f"{BASE}/cgi-bin/x")
    assert not rules.allows(f"{BASE}/ferdi/form.php")


async def test_every_discovered_url_gets_exactly_one_outcome() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        assert request.headers["user-agent"] == BROWSER_HEADERS["User-Agent"]
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS)
        if path == "/sitemap.xml":
            locs = "".join(
                f"<url><loc>{u}</loc></url>"
                for u in [CARD, CARD_COPY, TENDER, BLOCKED, SCRIPT, RUSSIAN]
            )
            return httpx.Response(200, text=f"<urlset>{locs}</urlset>")
        if path == "/ferdi/bloklanmis":
            return httpx.Response(403, text="Forbidden, please contact the administrator.")
        return httpx.Response(200, content=CARD_HTML, headers={"content-type": "text/html"})

    config = CrawlConfig(
        languages=frozenset({"az"}), delay_seconds=0, concurrency=2, runtime=False, documents=None
    )
    export, report = await crawl(config, transport=httpx.MockTransport(handler), progress=print)

    outcomes = {entry.url: (entry.outcome, entry.reason) for entry in report.urls}
    assert outcomes == {
        CARD: (UrlOutcome.EXTRACTED, None),
        CARD_COPY: (UrlOutcome.SKIPPED, "duplicate content"),
        TENDER: (UrlOutcome.SKIPPED, "out of scope: procurement tender notice"),
        BLOCKED: (UrlOutcome.FAILED, "HTTP 403"),
        SCRIPT: (UrlOutcome.SKIPPED, "disallowed by robots.txt"),
        RUSSIAN: (UrlOutcome.SKIPPED, "language not selected"),
    }
    assert [page.url for page in export.pages] == [CARD]
    assert export.crawl.outcomes == {
        UrlOutcome.EXTRACTED: 1,
        UrlOutcome.SKIPPED: 4,
        UrlOutcome.FAILED: 1,
    }
    assert TENDER not in requested  # skipped without fetching
    assert SCRIPT not in requested


def test_robots_agents_named_together_share_their_rules() -> None:
    rules = RobotsRules(
        "User-agent: *\nUser-agent: other\nDisallow: /a\n\nUser-agent: x\nDisallow: /b"
    )
    assert not rules.allows(f"{BASE}/a")
    assert rules.allows(f"{BASE}/b")


async def test_a_busy_site_is_asked_again() -> None:
    asked: Counter[str] = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked[path] += 1
        if asked[path] == 1:  # the first try of everything fails, one way or the other
            if path == "/sitemap.xml":
                raise httpx.ConnectError("reset")
            return httpx.Response(503)
        if path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS)
        if path == "/sitemap.xml":
            return httpx.Response(200, text=f"<urlset><url><loc>{CARD}</loc></url></urlset>")
        return httpx.Response(200, content=CARD_HTML, headers={"content-type": "text/html"})

    config = CrawlConfig(delay_seconds=0, retry_seconds=0, runtime=False, documents=None)
    export, _ = await crawl(config, transport=httpx.MockTransport(handler), progress=print)
    assert [page.url for page in export.pages] == [CARD]
    assert set(asked.values()) == {2}


async def test_a_site_that_cannot_say_what_is_allowed_is_not_crawled() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(500)

    config = CrawlConfig(delay_seconds=0, retry_seconds=0, runtime=False, documents=None)
    with pytest.raises(httpx.HTTPStatusError):
        await crawl(config, transport=httpx.MockTransport(handler), progress=print)
    assert set(asked) == {"/robots.txt"}
