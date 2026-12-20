"""The dataset export: what the scraper writes, the browser stores, and the RAG service indexes.

Pages keep their structure as typed blocks so ingestion can split at headings, keep an FAQ
question with its answer, and repeat table headers, units, and footnotes on every row group.

abb-bank.az is rendered by Next.js from a headless CMS. Product tariff tabs and FAQ answers
exist only in the page's React Server Components payload, not in the rendered HTML, so the
scraper maps the page entry's CMS `sections` components to these blocks and records each
block's component and CMS id for tracing (DECISION_LOG.md, 2026-12-20).
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import Field

from abb_contracts.base import Contract

EXPORT_SCHEMA_VERSION: Final = 1


class SourceRef(Contract):
    """Where a block came from in the page's CMS data, so a cited value can be traced back."""

    component: str
    cms_id: int | None = None


class BlockBase(Contract):
    source: SourceRef | None = None


class HeadingBlock(BlockBase):
    type: Literal["heading"] = "heading"
    level: Annotated[int, Field(ge=1, le=6)]
    text: str


class ParagraphBlock(BlockBase):
    type: Literal["paragraph"] = "paragraph"
    text: str


class ListBlock(BlockBase):
    type: Literal["list"] = "list"
    ordered: bool
    items: list[str]


class TableBlock(BlockBase):
    """A table as rows of cell text. `header_rows` count the leading rows that are headers.

    Footnotes and the caption stay attached so a value like "1 AZN" keeps its condition
    ("domestic ATMs only") when the table is split into passages.
    """

    type: Literal["table"] = "table"
    caption: str | None = None
    rows: list[list[str]]
    header_rows: Annotated[int, Field(ge=0)] = 1
    footnotes: list[str] = Field(default_factory=list)


class Term(Contract):
    label: str
    value: str
    cms_id: int | None = None


class TermsBlock(BlockBase):
    """Label/value pairs, the way ABB lists a product's tariffs.

    Values are verbatim, line breaks included, because one value often carries several
    conditions: "Komissiya" holds a credit-side rate and a separate debit-side threshold.
    """

    type: Literal["terms"] = "terms"
    caption: str | None = None
    items: list[Term]


class FaqBlock(BlockBase):
    type: Literal["faq"] = "faq"
    question: str
    answer: str


Block = Annotated[
    HeadingBlock | ParagraphBlock | ListBlock | TableBlock | TermsBlock | FaqBlock,
    Field(discriminator="type"),
]


class LinkedDocument(Contract):
    """A file the page links to (for example a tariff PDF). Extracted text is optional."""

    url: str
    title: str | None = None
    media_type: str | None = None
    text: str | None = None


class Extraction(StrEnum):
    """How the page's blocks were obtained. `html` is the fallback and should stay rare."""

    CMS = "cms"
    HTML = "html"


class Page(Contract):
    url: str
    canonical_url: str
    title: str
    language: str
    collected_at: datetime
    content_hash: str
    extraction: Extraction
    breadcrumb: list[str] = Field(default_factory=list)
    published_on: date | None = None
    blocks: list[Block]
    linked_documents: list[LinkedDocument] = Field(default_factory=list)


class UrlOutcome(StrEnum):
    EXTRACTED = "extracted"
    SKIPPED = "skipped"
    FAILED = "failed"


class UrlReport(Contract):
    """What happened to one discovered URL. Every discovered URL gets exactly one entry.

    `reason` is a category that can be counted ("duplicate content", "HTTP error");
    `detail` holds the specifics (the page it duplicates, the redirect target).
    """

    url: str
    outcome: UrlOutcome
    reason: str | None = None
    detail: str | None = None
    http_status: int | None = None


class CrawlSummary(Contract):
    """Counts carried inside the export; the per-URL report is written next to it."""

    started_at: datetime
    finished_at: datetime
    seed_urls: list[str]
    outcomes: dict[UrlOutcome, int]
    reasons: dict[str, int]

    @classmethod
    def of(
        cls, started_at: datetime, finished_at: datetime, seeds: list[str], urls: list[UrlReport]
    ) -> "CrawlSummary":
        outcomes = dict.fromkeys(UrlOutcome, 0)
        reasons: dict[str, int] = {}
        for entry in urls:
            outcomes[entry.outcome] += 1
            if entry.outcome is not UrlOutcome.EXTRACTED:
                key = f"{entry.outcome.value}: {entry.reason or 'unspecified'}"
                reasons[key] = reasons.get(key, 0) + 1
        ordered = dict(sorted(reasons.items(), key=lambda item: -item[1]))
        return cls(
            started_at=started_at,
            finished_at=finished_at,
            seed_urls=seeds,
            outcomes=outcomes,
            reasons=ordered,
        )


class CrawlReport(Contract):
    summary: CrawlSummary
    urls: list[UrlReport]

    def count(self, outcome: UrlOutcome) -> int:
        return sum(1 for entry in self.urls if entry.outcome is outcome)


class DatasetExport(Contract):
    schema_version: Literal[1] = EXPORT_SCHEMA_VERSION
    source: str
    scraper_version: str
    generated_at: datetime
    pages: list[Page]
    crawl: CrawlSummary
