"""Passages keep their section, FAQ pairs stay whole, and split tables repeat headers."""

from datetime import UTC, datetime

from abb_contracts.export import (
    Block,
    Extraction,
    FaqBlock,
    HeadingBlock,
    ListBlock,
    Page,
    ParagraphBlock,
    ServicePoint,
    ServicePointKind,
    TableBlock,
    Term,
    TermsBlock,
)
from abb_contracts.snapshots import PassageType
from abb_rag.chunking import MAX_CHARS, chunk_page, chunk_service_point

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def _page(*blocks: Block, title: str = "TamKart Classic") -> Page:
    return Page(
        url="https://abb-bank.az/ferdi/kartlar/tamkart",
        canonical_url="https://abb-bank.az/ferdi/kartlar/tamkart",
        title=title,
        language="az",
        collected_at=NOW,
        content_hash="sha256:0",
        extraction=Extraction.CMS,
        blocks=list(blocks),
    )


def test_terms_keep_their_section_and_the_page_title_is_embedded() -> None:
    page = _page(
        HeadingBlock(level=1, text="TamKart Classic"),
        HeadingBlock(level=2, text="Sizin üçün vacib"),
        HeadingBlock(level=3, text="Tariflər"),
        TermsBlock(caption="Tariflər", items=[Term(label="Komissiya", value="Kredit üzrə - 2,5%")]),
    )
    [chunk] = chunk_page(page)
    assert chunk.passage_type is PassageType.TABLE
    assert chunk.heading_path == ("Sizin üçün vacib", "Tariflər")
    assert chunk.text == "Tariflər\nKomissiya: Kredit üzrə - 2,5%"
    assert chunk.embedding_input.startswith("TamKart Classic\nSizin üçün vacib > Tariflər\n\n")


def test_a_small_section_absorbs_its_subsections_but_not_its_siblings() -> None:
    page = _page(
        HeadingBlock(level=2, text="Üstünlüklər"),
        ParagraphBlock(text="Pulsuz kart."),
        HeadingBlock(level=3, text="Keşbek"),
        ParagraphBlock(text="2% keşbek."),
        HeadingBlock(level=2, text="Necə əldə etmək olar?"),
        ParagraphBlock(text="Onlayn sifariş edin."),
    )
    first, second = chunk_page(page)
    assert first.heading_path == ("Üstünlüklər",)
    assert first.text == "Pulsuz kart.\nKeşbek\n2% keşbek."
    assert second.heading_path == ("Necə əldə etmək olar?",)


def test_long_prose_is_split_with_overlap() -> None:
    sentences = [f"Cümlə nömrə {i} kart haqqında məlumat verir." for i in range(120)]
    paragraphs = [ParagraphBlock(text=" ".join(sentences[i : i + 6])) for i in range(0, 120, 6)]
    chunks = chunk_page(_page(HeadingBlock(level=2, text="Şərtlər"), *paragraphs))
    assert len(chunks) > 2
    assert all(len(c.text) <= MAX_CHARS + 200 for c in chunks)
    # The next passage starts with the end of the previous one.
    tail = chunks[0].text.splitlines()[-1].split(". ")[-1]
    assert chunks[1].text.startswith(tail.strip()) or tail.strip() in chunks[1].text


def test_faq_pairs_stay_whole_and_lists_keep_markers() -> None:
    page = _page(
        HeadingBlock(level=2, text="FAQ"),
        FaqBlock(question="Kartı necə sifariş edim?", answer="ABB mobile ilə."),
        ListBlock(ordered=True, items=["Tətbiqi açın", "Kartı seçin"]),
    )
    faq, steps = chunk_page(page)
    assert faq.passage_type is PassageType.FAQ
    assert faq.text == "Kartı necə sifariş edim?\nABB mobile ilə."
    assert steps.text == "1. Tətbiqi açın\n2. Kartı seçin"


def test_long_tables_repeat_caption_header_and_footnotes_in_every_group() -> None:
    rows = [["Xidmət", "Daxili ATM", "Xarici ATM"]] + [
        [f"Əməliyyat {i} üçün uzun bir ad", "0%", "1% (min. 1 AZN)"] for i in range(80)
    ]
    table = TableBlock(caption="Komissiyalar", rows=rows, footnotes=["* Yalnız ABB kartları"])
    chunks = chunk_page(_page(table))
    assert len(chunks) > 1
    for chunk in chunks:
        lines = chunk.text.splitlines()
        assert lines[:2] == ["Komissiyalar", "Xidmət | Daxili ATM | Xarici ATM"]
        assert lines[-1] == "* Yalnız ABB kartları"
        assert len(chunk.text) <= MAX_CHARS
    body = [line for c in chunks for line in c.text.splitlines()[2:-1]]
    assert len(body) == 80  # every row exactly once


def test_service_points_read_naturally_in_their_language() -> None:
    point = ServicePoint(
        id="atm:363",
        kind=ServicePointKind.ATM,
        language="az",
        name="ATM Gənclik Mall",
        address="Bakı ş., Fətəli Xan Xoyski 14",
        features=["Cash-in", "24/7"],
        source_url="https://abb-bank.az/atm",
    )
    chunk = chunk_service_point(point, "Bankomatlar")
    assert chunk.passage_type is PassageType.SERVICE_POINT
    assert chunk.text.splitlines() == [
        "Bankomat: ATM Gənclik Mall",
        "Ünvan: Bakı ş., Fətəli Xan Xoyski 14",
        "Xüsusiyyətlər: Cash-in, 24/7",
    ]


def test_a_row_longer_than_a_passage_is_cut_between_sentences() -> None:
    clause = "Kart itirildikdə bank dərhal məlumatlandırılmalıdır və kart bloklanır. "
    terms = TermsBlock(caption="Qaydalar", items=[Term(label="Məsuliyyət", value=clause * 60)])
    chunks = chunk_page(_page(terms))
    assert len(chunks) > 1
    assert all(len(chunk.text) <= MAX_CHARS for chunk in chunks)
    assert all(chunk.text.startswith("Qaydalar\n") for chunk in chunks)


def test_a_long_caption_is_kept_once_and_repeated_short() -> None:
    clause = "Müştəri bildirişini aldıqdan sonra bank əməliyyatı dayandırır. " * 15
    rows = [Term(label=f"Bənd {i}", value="Ödəniş müddəti 10 iş günüdür. " * 8) for i in range(12)]
    chunks = chunk_page(_page(TermsBlock(caption=clause.strip(), items=rows)))
    assert len(chunks) > 2
    assert sum(clause.strip() in chunk.text for chunk in chunks) == 1
    assert all(chunk.text.split("\n")[0].endswith("…") for chunk in chunks)
    assert all(len(chunk.text) <= MAX_CHARS for chunk in chunks)


def test_a_passage_without_letters_is_dropped() -> None:
    chart = TableBlock(rows=[["31%", "69%"]], header_rows=0)
    kept = ParagraphBlock(text="Komissiya 1% təşkil edir.")
    assert [chunk.text for chunk in chunk_page(_page(chart, kept))] == [kept.text]
    assert chunk_page(_page(ParagraphBlock(text="37"))) == []
    # Numbers next to words stay: only a passage with no letters at all is dropped.
    merged = chunk_page(_page(ParagraphBlock(text="37"), kept))
    assert [chunk.text for chunk in merged] == [f"37\n{kept.text}"]
