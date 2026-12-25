"""Build one exported page from fetched HTML: CMS payload first, visible text as fallback."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from abb_contracts.export import Block, Extraction, HeadingBlock, Page
from abb_scraper.cms import CmsExtractor, breadcrumb, heading_of
from abb_scraper.flight import extract_flight, find_page_entry, parse_rows
from abb_scraper.runtime import RuntimeData
from abb_scraper.text import LinkCollector, clean, html_blocks
from abb_scraper.widgets import Widgets

LANGUAGE_PREFIXES = ("en", "ru")
DEFAULT_LANGUAGE = "az"
_BOILERPLATE = ("header", "nav", "footer", "script", "style", "noscript", "form", "svg")


@dataclass(frozen=True)
class ParseFailure:
    reason: str


def language_of(url: str) -> str:
    first = urlparse(url).path.strip("/").split("/", 1)[0]
    return first if first in LANGUAGE_PREFIXES else DEFAULT_LANGUAGE


def content_hash(blocks: list[Block]) -> str:
    """Stable hash of the extracted content; pages of one language that share it are copies."""
    payload = json.dumps(
        [block.model_dump(mode="json", exclude={"source"}) for block in blocks],
        ensure_ascii=False,
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


def parse_page(
    url: str,
    html: str,
    collected_at: datetime,
    runtime: RuntimeData | None = None,
    empty_components: Counter[str] | None = None,
) -> Page | ParseFailure:
    """Build a page from its HTML. Runtime data fills widget placeholders when given;
    components that yield no text are added to `empty_components` when given."""
    soup = BeautifulSoup(html, "lxml")
    canonical_tag = soup.find("link", rel="canonical")
    canonical = str(canonical_tag["href"]) if canonical_tag and canonical_tag.get("href") else url
    links = LinkCollector(base_url=url)

    entry = find_page_entry(parse_rows(extract_flight(html)), urlparse(url).path)
    blocks: list[Block] = []
    trail: list[str] = []
    published_on: date | None = None
    title: str | None = None
    extraction = Extraction.CMS

    if entry is not None:
        widgets = Widgets(runtime, language_of(url), links) if runtime is not None else None
        extractor = CmsExtractor(links, widgets)
        blocks = extractor.extract(entry)
        if empty_components is not None:
            empty_components.update(extractor.empty_components)
        if not any(not isinstance(block, HeadingBlock) for block in blocks):
            # The CMS page exists but holds nothing beyond its title (menu placeholders,
            # or lists such as branches that the browser loads at runtime).
            return ParseFailure("no content in CMS entry")
        trail = breadcrumb(entry)
        title = heading_of(entry)
        published_on = _date(entry.get("date"))
    else:
        extraction = Extraction.HTML
        links = LinkCollector(base_url=url)
        main = soup.find("main") or soup.body
        if main is not None:
            for tag in main.find_all(_BOILERPLATE):
                tag.decompose()
            blocks = html_blocks(str(main), links)

    if not blocks:
        return ParseFailure("no text content found")

    if not title:
        heading = soup.find("h1")
        title = clean(heading.get_text(" ")) if heading else None
    if not title and soup.title:
        title = clean(soup.title.get_text(" "))

    return Page(
        url=url,
        canonical_url=canonical,
        title=title or canonical,
        language=language_of(url),
        collected_at=collected_at,
        content_hash=content_hash(blocks),
        extraction=extraction,
        breadcrumb=trail,
        published_on=published_on,
        blocks=blocks,
        linked_documents=list(links.documents.values()),
    )


def _date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None
