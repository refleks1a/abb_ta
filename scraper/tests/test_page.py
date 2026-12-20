"""Extraction from real abb-bank.az pages captured on 2026-12-20 (gzipped fixtures)."""

import gzip
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from abb_contracts.export import (
    Extraction,
    FaqBlock,
    HeadingBlock,
    ListBlock,
    Page,
    TableBlock,
    TermsBlock,
)
from abb_scraper.page import ParseFailure, parse_page
from abb_scraper.text import LinkCollector, html_blocks

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 20, tzinfo=UTC)
CARD_URL = "https://abb-bank.az/ferdi/kartlar/kredit-kartlari/tamkart-visa-classic"


def _page(name: str, url: str) -> Page:
    html = gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes()).decode()
    page = parse_page(url, html, NOW)
    assert isinstance(page, Page), page
    return page


@pytest.fixture(scope="module")
def card() -> Page:
    return _page("card-credit", CARD_URL)


def test_tariff_value_is_traceable_to_its_cms_row(card: Page) -> None:
    """ROADMAP Day 1: a fee keeps its product, row label, qualifiers and CMS identity."""
    tariffs = next(b for b in card.blocks if isinstance(b, TermsBlock) and b.caption == "Tariflər")
    commission = next(term for term in tariffs.items if term.label == "Komissiya")

    assert commission.value == (
        "Kredit üzrə - 2,5% ( min. 2 AZN);\n"
        "Debet üzrə - Aylıq 3 000 AZN-dək pulsuz, 3 000 AZN-dən yuxarı 1% (min. 1 AZN)"
    )
    assert commission.cms_id == 11861
    assert tariffs.source is not None
    assert (tariffs.source.component, tariffs.source.cms_id) == ("tabs.terms-grid", 1609)
    assert card.title == "TamKart Classic"
    assert card.breadcrumb == ["Fərdi", "Kartlar", "Kredit kartları"]


def test_visible_tab_names_are_headings_and_internal_cms_names_are_not(card: Page) -> None:
    headings = [b.text for b in card.blocks if isinstance(b, HeadingBlock)]
    assert "Tariflər" in headings
    assert "Sual-cavab" in headings
    assert not any("Credit / Tariffs" in text for text in headings)


def test_faq_answers_come_from_the_payload(card: Page) -> None:
    faqs = [b for b in card.blocks if isinstance(b, FaqBlock)]
    assert len(faqs) == 6
    side = next(f for f in faqs if "debet və ya kredit tərəfi" in f.question)
    assert side.answer.startswith("TamKart ATM və POS terminallara daxil edildikdə 2 seçim")


def test_forms_and_banners_are_left_out(card: Page) -> None:
    text = card.model_dump_json()
    assert "Davam et" not in text  # credit application consent form
    assert "4.9 reytinq" not in text  # app download banner


def test_hero_statistics_put_the_label_first(card: Page) -> None:
    hero = next(b for b in card.blocks if isinstance(b, TermsBlock) and b.caption is None)
    assert ("Qiymət", "5 il pulsuz") in [(t.label, t.value) for t in hero.items]


def test_stepper_becomes_an_ordered_list(card: Page) -> None:
    steps = next(b for b in card.blocks if isinstance(b, ListBlock) and b.ordered)
    assert steps.items[0].startswith("Onlayn müraciət edin:")


def test_tariff_pdf_is_recorded_with_its_label(card: Page) -> None:
    assert [(d.title, d.url) for d in card.linked_documents] == [
        (
            "Bütün kart tarifləri (PDF)",
            "https://cdn.abb-bank.az/Oed_nis_kartlari_06_10_2026_5080ef41e2.pdf",
        )
    ]


def test_article_body_is_resolved_and_lead_not_duplicated() -> None:
    url = "https://abb-bank.az/xeberler/azerbaycan-beynelxalq-bankindan-is-adamlari-ucun-daha-bir-imkan"
    page = _page("news", url)
    paragraphs = [b.text for b in page.blocks if b.type == "paragraph"]
    assert page.extraction is Extraction.CMS
    assert page.published_on == date(2020, 6, 24)
    assert page.breadcrumb == ["Fərdi", "Xəbərlər"]
    assert len(paragraphs) >= 3
    assert not any(p.endswith("...") for p in paragraphs)


def test_merged_table_cells_fill_every_slot_they_cover() -> None:
    markup = """
    <table>
      <tr><td>Platforma</td><td colspan="2">Məbləğ</td></tr>
      <tr><td rowspan="2">AZIPS</td><td>AZN</td><td>0.15%</td></tr>
      <tr><td>USD</td><td>-</td></tr>
    </table>"""
    (table,) = html_blocks(markup, LinkCollector("https://abb-bank.az/"))
    assert isinstance(table, TableBlock)
    assert table.rows == [
        ["Platforma", "Məbləğ", "Məbləğ"],
        ["AZIPS", "AZN", "0.15%"],
        ["AZIPS", "USD", "-"],
    ]
    assert table.header_rows == 1


def test_cms_entry_without_content_is_not_replaced_by_page_chrome() -> None:
    html = (
        "<html><body><header>Menu Fərdi Biznes</header><div>Footer text</div><script>"
        'self.__next_f.push([1,"1:{\\"slug\\":\\"bos\\",\\"title\\":\\"Boş\\",\\"sections\\":[]}\\n"])'
        "</script></body></html>"
    )
    result = parse_page("https://abb-bank.az/ferdi/bos", html, NOW)
    assert result == ParseFailure("no content in CMS entry")


def test_html_comments_never_become_text() -> None:
    markup = "<!--$!--><p>Mətn<!--[if gte mso 9]><xml>w</xml><![endif]--></p><!--/$-->"
    blocks = html_blocks(markup, LinkCollector("https://abb-bank.az/"))
    assert [b.model_dump(exclude={"source"}) for b in blocks] == [
        {"type": "paragraph", "text": "Mətn"}
    ]
