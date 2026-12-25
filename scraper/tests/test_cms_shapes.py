"""CMS shapes the first full crawl's census exposed: each used to yield no text."""

from abb_contracts.export import TableBlock, TermsBlock
from abb_scraper.cms import CmsExtractor
from abb_scraper.text import LinkCollector


def _extract(*sections: dict[str, object]) -> tuple[CmsExtractor, LinkCollector]:
    links = LinkCollector("https://abb-bank.az/")
    extractor = CmsExtractor(links)
    extractor.extract({"title": "Page", "sections": list(sections)})
    return extractor, links


def test_a_table_stored_as_html_text_becomes_a_table() -> None:
    extractor, _ = _extract(
        {
            "__component": "ui-sections.single-table",
            "id": 223,
            "title": "Ödənişlər və rüsumlar",
            "table": "<table><tr><td>Xidmət</td><td>Haqq</td></tr>"
            "<tr><td>Kartın buraxılışı</td><td>Pulsuz</td></tr></table>",
        }
    )
    table = next(b for b in extractor.blocks if isinstance(b, TableBlock))
    assert table.rows == [["Xidmət", "Haqq"], ["Kartın buraxılışı", "Pulsuz"]]
    assert not extractor.empty_components


def test_untitled_records_become_terms_and_the_note_is_kept() -> None:
    extractor, _ = _extract(
        {
            "__component": "ui-sections.commission-fees",
            "id": 75,
            "title": "DigiTransfer ilə xaricə pul köçürmə tarifləri",
            "note": "Kampaniya çərçivəsində ilk köçürmə komissiyasızdır.",
            "fees": [
                {"id": 272, "country": "Avropa ölkələri", "amount": "6 EUR-dan başlayaraq",
                 "description": None},
                {"id": 273, "country": "Amerika Birləşmiş Ştatları",
                 "amount": "6 USD-dən başlayaraq", "description": None},
            ],
        }
    )  # fmt: skip
    terms = next(b for b in extractor.blocks if isinstance(b, TermsBlock))
    assert terms.caption == "DigiTransfer ilə xaricə pul köçürmə tarifləri"
    assert (terms.items[0].label, terms.items[0].value) == (
        "Avropa ölkələri",
        "6 EUR-dan başlayaraq",
    )
    assert any("komissiyasızdır" in getattr(b, "text", "") for b in extractor.blocks)


def test_documents_inside_report_tabs_are_recorded_with_the_tab_name() -> None:
    _, links = _extract(
        {
            "__component": "ui-sections.business-account",
            "id": 10,
            "tab_contents": [
                {
                    "title": "Maliyyə vəziyyəti",
                    "files": {
                        "cards": [
                            {
                                "title": "2026-cı il, III rüb üzrə",
                                "document": {
                                    "url": "https://cdn.abb-bank.az/q3_0123456789.pdf",
                                    "ext": ".pdf",
                                    "mime": "application/pdf",
                                },
                            }
                        ]
                    },
                }
            ],
        }
    )
    assert [(d.url, d.title) for d in links.documents.values()] == [
        ("https://cdn.abb-bank.az/q3_0123456789.pdf", "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə")
    ]


def test_tracking_parameters_do_not_make_one_file_look_like_many() -> None:
    links = LinkCollector("https://abb-bank.az/")
    links.add("https://cdn.abb-bank.az/Real_Estate_az.pdf?_gl=1*17xxp81*_ga*MTc0", "Study")
    links.add("https://cdn.abb-bank.az/Real_Estate_az.pdf?utm_source=x", "Study")
    assert list(links.documents) == ["https://cdn.abb-bank.az/Real_Estate_az.pdf"]


def test_paragraphs_in_one_cell_stay_apart() -> None:
    extractor, _ = _extract(
        {
            "__component": "ui-sections.single-table",
            "id": 1,
            "table": "<table><tr><td>Xidmət</td><td>Haqq</td></tr><tr><td>Köçürmə</td>"
            "<td><p>10 AZN</p><p>min. <b>2</b> AZN</p></td></tr></table>",
        }
    )
    table = next(b for b in extractor.blocks if isinstance(b, TableBlock))
    assert table.rows[1] == ["Köçürmə", "10 AZN\nmin. 2 AZN"]
