"""Turn documents linked from pages (tariff PDFs, rules, reports) into exported pages.

A tariff PDF often holds values that no web page repeats, so its text is extracted, with
tables kept as rows and columns: "VISA Classic, 1 illik: 10" only makes sense with both the
row and the column. pdfplumber finds the tables; text outside them becomes paragraphs, in
page order.

Scope: PDFs linked from crawled pages. Other formats are reported and skipped (the two
spreadsheets the site links are prize-draw winner lists, which are personal data). Of the
report pages (≈550 disclosures since 2016, and similar series on the documents page), only
the latest edition of each report type is extracted by default (see `archive`). Downloads
are cached by URL when the file name carries the CMS's content hash, as such a file never
changes in place.
"""

import asyncio
import hashlib
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import pdfplumber

from abb_contracts.export import (
    Block,
    Extraction,
    HeadingBlock,
    Page,
    ParagraphBlock,
    TableBlock,
    UrlOutcome,
    UrlReport,
)
from abb_scraper.archive import ArchiveScope, is_archive_page, latest_editions
from abb_scraper.page import ParseFailure, content_hash
from abb_scraper.text import clean

MAX_BYTES = 60 * 1024 * 1024
_AZERBAIJANI = set("əğışçöüƏĞİŞÇÖÜ")
_CONTENT_HASH = re.compile(r"_[0-9a-f]{10}$")  # the suffix the CMS gives a file name
_LINE_GAP = 1.6  # a vertical gap above this many line heights starts a new paragraph


@dataclass(frozen=True)
class DocumentConfig:
    archive: ArchiveScope = ArchiveScope.LATEST
    cache_dir: Path | None = None
    delay_seconds: float = 0.5


@dataclass
class LinkedFrom:
    """Where a document is linked: the pages, their languages, and the link titles."""

    pages: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    titles: list[tuple[str, str]] = field(default_factory=list)
    """(language of the linking page, link title)."""


def linked_documents(pages: list[Page]) -> dict[str, LinkedFrom]:
    found: dict[str, LinkedFrom] = {}
    for page in pages:
        for document in page.linked_documents:
            entry = found.setdefault(document.url, LinkedFrom())
            entry.pages.append(page.url)
            entry.languages.append(page.language)
            if document.title:
                entry.titles.append((page.language, document.title))
    return found


def scope_reason(
    url: str, linked: LinkedFrom, config: DocumentConfig, latest: set[str]
) -> str | None:
    """Why a linked document is not extracted, or None to extract it.

    `latest` holds the archive's latest editions; documents also linked from an ordinary
    page are always in scope.
    """
    if not urlparse(url).path.lower().endswith(".pdf"):
        return "not a PDF"
    if not all(is_archive_page(page) for page in linked.pages):
        return None
    if config.archive is ArchiveScope.NONE:
        return "report page document (excluded)"
    if config.archive is ArchiveScope.LATEST and url not in latest:
        return "older or discontinued edition of a periodic report"
    return None


async def extract_documents(
    client: httpx.AsyncClient,
    pages: list[Page],
    config: DocumentConfig,
    log: Callable[[str], None],
    count: Callable[[int, int], None] | None = None,
) -> tuple[list[Page], list[UrlReport]]:
    documents: list[Page] = []
    reports: list[UrlReport] = []
    linked = linked_documents(pages)
    latest = latest_editions(pages)
    todo = []
    for url, sources in sorted(linked.items()):
        reason = scope_reason(url, sources, config, latest)
        if reason:
            reports.append(UrlReport(url=url, outcome=UrlOutcome.SKIPPED, reason=reason))
        else:
            todo.append((url, sources))
    log(f"{len(linked)} linked documents, {len(todo)} to extract")
    for done, (url, sources) in enumerate(todo, 1):
        if count:
            count(done, len(todo))
        payload, report = await _download(client, url, config)
        if payload is None:
            reports.append(report)
            continue
        result = await asyncio.to_thread(parse_pdf, url, payload, sources, datetime.now(UTC))
        if isinstance(result, ParseFailure):
            reports.append(
                UrlReport(
                    url=url, outcome=UrlOutcome.SKIPPED, http_status=200, reason=result.reason
                )
            )
        else:
            documents.append(result)
            reports.append(report)
        if done % 25 == 0 or done == len(todo):
            log(f"  {done}/{len(todo)} documents")
    return documents, reports


def parse_pdf(
    url: str, payload: bytes, linked: LinkedFrom, collected_at: datetime
) -> Page | ParseFailure:
    try:
        pdf = pdfplumber.open(io.BytesIO(payload))
    except Exception as exc:  # pdfminer raises many types for damaged files
        return ParseFailure(f"unreadable PDF ({type(exc).__name__})")
    blocks: list[Block] = []
    try:
        with pdf:
            for page in pdf.pages:
                blocks.extend(_page_blocks(page))
            page_count = len(pdf.pages)
    except Exception as exc:  # one damaged page must not end the crawl
        return ParseFailure(f"unreadable PDF page ({type(exc).__name__})")
    text = " ".join(_block_text(block) for block in blocks)
    if len(text) < 40 * max(page_count, 1) and not any(isinstance(b, TableBlock) for b in blocks):
        return ParseFailure("no text layer (scanned PDF)")
    language = detect_language(text, linked.languages)
    title = _title(url, linked, language)
    digest = content_hash(blocks)  # before the title: one file linked under two names is one
    blocks.insert(0, HeadingBlock(level=1, text=title))
    return Page(
        url=url,
        canonical_url=url,
        title=title,
        language=language,
        collected_at=collected_at,
        content_hash=digest,
        extraction=Extraction.DOCUMENT,
        breadcrumb=[],
        blocks=blocks,
    )


def detect_language(text: str, linked_languages: list[str]) -> str:
    """Russian if mostly Cyrillic, Azerbaijani if it uses Azerbaijani letters, else English.

    The linking pages' language is not enough: Russian pages link Azerbaijani tariff PDFs.
    """
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return linked_languages[0] if linked_languages else "az"
    cyrillic = sum(1 for ch in letters if "\u0400" <= ch <= "\u04ff")
    if cyrillic / len(letters) > 0.3:
        return "ru"
    if sum(1 for ch in letters if ch in _AZERBAIJANI) / len(letters) > 0.01:
        return "az"
    return "en"


def _page_blocks(page: Any) -> list[Block]:
    """Tables and paragraphs of one PDF page, in reading order (top to bottom)."""
    tables = page.find_tables()
    boxes = [table.bbox for table in tables]

    def outside(obj: dict[str, Any]) -> bool:
        x = (obj["x0"] + obj["x1"]) / 2
        y = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= x <= x1 and top <= y <= bottom for x0, top, x1, bottom in boxes)

    items: list[tuple[float, Block | str, float]] = []
    for line in page.filter(outside).extract_text_lines(return_chars=False):
        text = clean(line["text"])
        if text:
            items.append((line["top"], text, line["bottom"] - line["top"]))
    for table in tables:
        block = table_block(table.extract())
        if block is not None:
            items.append((table.bbox[1], block, 0.0))
    items.sort(key=lambda item: item[0])

    blocks: list[Block] = []
    lines: list[str] = []
    last_bottom: float | None = None
    for top, item, height in items:
        if isinstance(item, str):
            if lines and last_bottom is not None and top - last_bottom > _LINE_GAP * max(height, 1):
                blocks.append(ParagraphBlock(text="\n".join(lines)))
                lines = []
            lines.append(item)
            last_bottom = top + height
        else:
            if lines:
                blocks.append(ParagraphBlock(text="\n".join(lines)))
                lines = []
            blocks.append(item)
            last_bottom = None
    if lines:
        blocks.append(ParagraphBlock(text="\n".join(lines)))
    return blocks


def table_block(raw: list[list[str | None]]) -> TableBlock | None:
    """A table block from pdfplumber cells.

    Leading rows with at most two filled cells are section titles ("1.1 VISA ödəniş sistemi
    üzrə") and become the caption. The next row is the header when it is mostly words.
    Merged cells arrive as empty cells and stay empty: filling them would guess.
    """
    rows = [[clean(cell or "").replace("\n", " ") for cell in row] for row in raw]
    rows = [row for row in rows if any(row)]
    if not rows:
        return None
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    keep = [i for i in range(width) if any(row[i] for row in rows)]
    rows = [[row[i] for i in keep] for row in rows]
    captions: list[str] = []
    while rows and sum(1 for cell in rows[0] if cell) <= 2 and len(rows[0]) > 2:
        captions.append(" ".join(cell for cell in rows.pop(0) if cell))
    if not rows:
        return None
    if len(rows) == 1 and len(rows[0]) == 1:
        return None
    header = 1 if len(rows) > 1 and _mostly_words(rows[0]) else 0
    return TableBlock(caption=" / ".join(captions) or None, rows=rows, header_rows=header)


def _mostly_words(row: list[str]) -> bool:
    filled = [cell for cell in row if cell]
    numeric = sum(1 for cell in filled if re.fullmatch(r"[\d\s.,%+\-–/()]+", cell))
    return bool(filled) and numeric <= len(filled) // 3


def _block_text(block: Block) -> str:
    if isinstance(block, (ParagraphBlock, HeadingBlock)):
        return block.text
    if isinstance(block, TableBlock):
        return " ".join(" ".join(row) for row in block.rows)
    return ""


_CALL_TO_ACTION = (
    "view", "see ", "here", "click", "download", "link", "burada", "buradan", "keçid",
    "yüklə", "bax", "rekvizitlərlə", "ərizələrini", "ссылк", "здесь", "перейти", "скачать",
    "подробнее", "заявк",
)  # fmt: skip


def _title(url: str, linked: LinkedFrom, language: str) -> str:
    """The first descriptive link text ("Bütün kart tarifləri (PDF)"), preferring links on
    pages in the document's language, else the file name.

    Link texts such as "View all tariffs" or "buradan" name the action, not the document,
    and PDF metadata titles are unreliable ("PowerPoint Presentation").
    """
    ordered = sorted(linked.titles, key=lambda pair: pair[0] != language)
    for _, title in ordered:
        lowered = title.lower()
        if (
            len(title.split()) >= 3
            and not lowered.startswith("http")
            and not any(word in lowered for word in _CALL_TO_ACTION)
        ):
            return title
    stem = Path(urlparse(url).path).stem
    stem = _CONTENT_HASH.sub("", stem)
    return clean(stem.replace("%20", " ").replace("_", " ")) or url


async def _download(
    client: httpx.AsyncClient, url: str, config: DocumentConfig
) -> tuple[bytes | None, UrlReport]:
    cache = _cache_path(config, url)
    if cache is not None and await asyncio.to_thread(cache.exists):
        return await asyncio.to_thread(cache.read_bytes), UrlReport(
            url=url, outcome=UrlOutcome.EXTRACTED, http_status=200, reason="cached download"
        )
    try:
        response = await client.get(url)
    except httpx.TransportError as exc:
        detail = f"{type(exc).__name__}: {exc}"[:300]
        return None, UrlReport(
            url=url, outcome=UrlOutcome.FAILED, reason="network error", detail=detail
        )
    finally:
        await asyncio.sleep(config.delay_seconds)
    if response.status_code != 200:
        return None, UrlReport(
            url=url,
            outcome=UrlOutcome.FAILED,
            http_status=response.status_code,
            reason=f"HTTP {response.status_code}",
        )
    payload = response.content
    if len(payload) > MAX_BYTES:
        return None, UrlReport(url=url, outcome=UrlOutcome.SKIPPED, reason="file too large")
    if not payload.startswith(b"%PDF"):
        return None, UrlReport(
            url=url, outcome=UrlOutcome.SKIPPED, http_status=200, reason="not a PDF file"
        )
    if cache is not None:
        await asyncio.to_thread(_write, cache, payload)
    return payload, UrlReport(url=url, outcome=UrlOutcome.EXTRACTED, http_status=200)


def _write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _cache_path(config: DocumentConfig, url: str) -> Path | None:
    """Where a download is kept, or None for a file that may change under the same name."""
    if config.cache_dir is None or not _CONTENT_HASH.search(Path(urlparse(url).path).stem):
        return None
    return config.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".pdf")
