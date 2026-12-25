"""Linked PDFs: tables keep rows and columns, language comes from the text, scope is explicit."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from abb_contracts.export import Extraction, LinkedDocument, Page, ParagraphBlock, TableBlock
from abb_scraper import documents
from abb_scraper.archive import ArchiveScope
from abb_scraper.documents import (
    DocumentConfig,
    LinkedFrom,
    detect_language,
    linked_documents,
    parse_pdf,
    scope_reason,
    table_block,
)
from abb_scraper.page import ParseFailure

PDF = (Path(__file__).parent / "fixtures" / "travel-card-tariffs-en.pdf").read_bytes()
URL = "https://cdn.abb-bank.az/Travel_Card_tariffs_EN_17_06_2026_322ffc7f46.pdf"
NOW = datetime(2026, 12, 20, tzinfo=UTC)


def test_tariff_pdf_tables_keep_their_header_and_values() -> None:
    page = parse_pdf(URL, PDF, LinkedFrom(["p"], ["en"], [("en", "View all tariffs")]), NOW)
    assert isinstance(page, Page)
    assert page.extraction is Extraction.DOCUMENT
    assert page.language == "en"
    assert page.title == "Travel Card tariffs EN 17 06 2026"  # "View all tariffs" names a link
    tables = [b for b in page.blocks if isinstance(b, TableBlock)]
    basics = tables[0]
    assert basics.header_rows == 1
    header, values = basics.rows[0], basics.rows[1]
    assert dict(zip(header, values, strict=True))["Card price"] == "200 AZN"
    assert any(isinstance(b, ParagraphBlock) and "Basic Information" in b.text
               for b in page.blocks)  # fmt: skip


def test_section_rows_become_the_caption_and_merged_cells_stay_empty() -> None:
    block = table_block(
        [
            ["1.1", "VISA ödəniş sistemi üzrə", None, None],
            [None, "Müddət", "VISA Classic", "VISA Gold"],
            ["1.1.1", "1 illik", "10", "30"],
            ["1.1.2", "2 illik", "15", None],
        ]
    )
    assert block is not None
    assert block.caption == "1.1 VISA ödəniş sistemi üzrə"
    assert block.header_rows == 1
    assert block.rows[0] == ["", "Müddət", "VISA Classic", "VISA Gold"]
    assert block.rows[2] == ["1.1.2", "2 illik", "15", ""]


def test_language_comes_from_the_text_not_the_linking_page() -> None:
    assert detect_language("ABB ASC-də ödəniş kartları üzrə TARİF CƏDVƏLİ", ["ru"]) == "az"
    assert detect_language("Тарифы по картам ABB", ["az"]) == "ru"
    assert detect_language("General Card Tariffs", ["az"]) == "en"


def test_scope_keeps_the_archive_s_latest_editions_unless_told_otherwise() -> None:
    archive = LinkedFrom(["https://abb-bank.az/haqqimizda/hesabatlar"], ["az"], [])
    product = LinkedFrom(["https://abb-bank.az/ferdi/kartlar"], ["az"], [])
    latest, older = "https://cdn.abb-bank.az/q3.pdf", "https://cdn.abb-bank.az/q2.pdf"
    default = DocumentConfig()
    assert scope_reason(latest, archive, default, {latest}) is None
    assert scope_reason(older, archive, default, {latest}) == (
        "older or discontinued edition of a periodic report"
    )
    assert scope_reason(older, archive, DocumentConfig(archive=ArchiveScope.ALL), set()) is None
    assert scope_reason(latest, archive, DocumentConfig(archive=ArchiveScope.NONE), {latest}) == (
        "report page document (excluded)"
    )
    assert scope_reason(older, product, default, set()) is None  # linked from a product page
    assert scope_reason("https://cdn.abb-bank.az/winners.xlsx", product, default, set()) == (
        "not a PDF"
    )


def test_a_document_linked_from_many_pages_is_listed_once() -> None:
    def page(url: str, language: str) -> Page:
        return Page(
            url=url, canonical_url=url, title="t", language=language, collected_at=NOW,
            content_hash="sha256:0", extraction=Extraction.CMS, blocks=[],
            linked_documents=[LinkedDocument(url=URL, title="Tariffs")],
        )  # fmt: skip

    found = linked_documents(
        [page("https://abb-bank.az/a", "az"), page("https://abb-bank.az/en/a", "en")]
    )
    assert list(found) == [URL]
    assert found[URL].languages == ["az", "en"]


def test_the_same_file_under_two_link_titles_has_one_content_hash() -> None:
    first = parse_pdf(URL, PDF, LinkedFrom(["a"], ["en"], [("en", "Travel Card tariffs")]), NOW)
    second = parse_pdf(
        URL + "?v=2", PDF, LinkedFrom(["b"], ["az"], [("az", "Kart tarifləri")]), NOW
    )
    assert isinstance(first, Page)
    assert isinstance(second, Page)
    assert first.title != second.title
    assert first.content_hash == second.content_hash


def test_one_damaged_page_is_reported_instead_of_ending_the_crawl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(page: object) -> list[object]:
        raise ValueError("bad stream")

    monkeypatch.setattr(documents, "_page_blocks", broken)
    result = parse_pdf(URL, PDF, LinkedFrom(["p"], ["en"], []), NOW)
    assert result == ParseFailure("unreadable PDF page (ValueError)")


def test_only_files_that_cannot_change_in_place_are_cached(tmp_path: Path) -> None:
    config = DocumentConfig(cache_dir=tmp_path)
    assert documents._cache_path(config, URL) is not None
    assert documents._cache_path(config, "https://abbmiles.az/documents/telimat.pdf") is None
