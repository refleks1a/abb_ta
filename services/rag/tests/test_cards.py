"""Card pages are grouped into cards, and comparison rows are read and checked."""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from abb_contracts.chat import Source
from abb_contracts.snapshots import CardType, PassageType
from abb_rag.cards import Card, build_catalog
from abb_rag.comparison import (
    STANDARD_ROWS,
    CardEvidence,
    RowReader,
    comparison_prompt,
    table_schema,
)

SITE = "https://abb-bank.az"


def test_the_catalog_groups_languages_and_skips_index_pages() -> None:
    pages = [
        (uuid4(), f"{SITE}/ferdi/kartlar", "Kartlar", "az"),
        (uuid4(), f"{SITE}/ferdi/kartlar/kredit-kartlari", "Kredit kartları", "az"),
        (uuid4(), f"{SITE}/ferdi/kartlar/debet-kartlari/tam-visa", "Tam Visa", "az"),
        (uuid4(), f"{SITE}/ferdi/kartlar/kredit-kartlari/gold", "TamKart Gold Kredit", "az"),
        (uuid4(), f"{SITE}/en/ferdi/kartlar/kredit-kartlari/gold", "TamKart Gold Credit", "en"),
        # The same card served at a second address, outside both sections.
        (uuid4(), f"{SITE}/ferdi/kartlar/tam-visa-2", "Tam Visa", "az"),
        (uuid4(), f"{SITE}/ferdi/kartlar/alpha", "Alpha", "az"),
    ]
    catalog = build_catalog(pages)
    assert [(card.card_id, card.card_type) for card in catalog.cards] == [
        ("kredit-kartlari/gold", CardType.CREDIT),
        ("alpha", CardType.DEBIT),
        ("debet-kartlari/tam-visa", CardType.DEBIT),
    ]
    gold = catalog.by_name("tamkart gold credit", "en")
    assert gold is not None
    assert gold.page_ids(("ru", "en", "az", "en")) == [pages[4][0], pages[3][0]]
    assert catalog.by_id("alpha").name("ru") == "Alpha"  # type: ignore[union-attr]
    assert catalog.by_name("Gold", "en") is None


def _source(number: int) -> Source:
    return Source(
        passage_id=uuid4(),
        dataset_id=uuid4(),
        passage_type=PassageType.TABLE,
        heading_path=[],
        text="Komissiya: 2,5%",
        page_url=SITE,
        page_title="Card",
        language="az",
        collected_at=datetime(2026, 12, 20, tzinfo=UTC),
        number=number,
        score=1.0,
    )


@pytest.fixture
def evidence() -> CardEvidence:
    cards = [Card(name, CardType.CREDIT, {"az": name}) for name in ("Gold", "Max")]
    return CardEvidence(cards, [[_source(1), _source(2)], [_source(3)]])


def _table(*rows: dict[str, object]) -> str:
    return json.dumps({"rows": list(rows)}, ensure_ascii=False)


def test_rows_are_read_as_each_one_closes(evidence: CardEvidence) -> None:
    reader = RowReader(evidence, "az")
    assert reader.feed('{"ro') == []
    assert reader.feed('ws": [{"attribute": "Faiz {illik}", "card_1": "22% [1]",') == []
    [row] = reader.feed(' "card_2": "27% [3]"},\n {"attr')
    assert row.attribute == "Faiz {illik}"  # braces in a value do not end the row
    assert [cell.text for cell in row.cells] == ["22%", "27%"]
    [last] = reader.feed('ibute": "Limit", "card_1": "30 000 AZN [2, 1]", "card_2": null}]}')
    assert last.cells[0].cited_passage_ids == [
        evidence.by_card[0][1].passage_id,
        evidence.by_card[0][0].passage_id,
    ]
    assert last.cells[1].text == "Yüklənmiş məlumatlarda tapılmadı"
    assert reader.feed("\n") == []


def test_rows_do_not_depend_on_how_the_text_is_cut(evidence: CardEvidence) -> None:
    text = _table(
        {"attribute": "Faiz", "card_1": "22% [1]", "card_2": "27% [3]"},
        {"attribute": "Müddət", "card_1": None, "card_2": "5 il [3]"},
    )
    whole = RowReader(evidence, "az").feed(text)
    reader = RowReader(evidence, "az")
    assert [row for char in text for row in reader.feed(char)] == whole
    assert len(whole) == 2


def test_a_table_cut_off_at_the_token_limit_keeps_its_finished_rows(
    evidence: CardEvidence,
) -> None:
    text = _table(
        {"attribute": "Rate", "card_1": "22% [1]", "card_2": "27% [3]"},
        {"attribute": "Term", "card_1": "5 years [1]", "card_2": "5 years [3]"},
    )
    assert [row.attribute for row in RowReader(evidence, "en").feed(text[:-20])] == ["Rate"]


@pytest.mark.parametrize(
    "cell", ["27%", "27% [1]", "[3]", "27% [9]", None, "Not stated [3]", "Не указано. [3]"]
)
def test_a_cell_without_a_source_of_its_own_card_is_unknown(
    cell: object, evidence: CardEvidence
) -> None:
    text = _table({"attribute": "Rate", "card_1": "22% [1]", "card_2": cell})
    [row] = RowReader(evidence, "en").feed(text)
    assert row.cells[1].text == "Not found in the uploaded data"
    assert row.cells[1].cited_passage_ids == []


def test_the_table_schema_has_one_field_per_card() -> None:
    row = table_schema(3)["properties"]["rows"]["items"]
    assert row["required"] == ["attribute", "card_1", "card_2", "card_3"]
    assert row["additionalProperties"] is False


@pytest.mark.parametrize(
    ("attribute", "cell", "kept"),
    [
        ("Price", "5 years", False),  # the card's validity, filling a missing price
        ("Xidmət haqqı", "5 il", False),
        ("Стоимость", "5 лет", False),
        ("Price", "30 ₼ for 5 years", True),
        ("Price", "Free for 5 years", True),
        ("Card price", "0 / 10 AZN", True),
        ("Komissiya", "Pulsuz", True),
        ("Cash withdrawal fee", "2.5% (min. 2 AZN)", True),
        ("Annual interest rate", "Up to 60 days", False),
        ("İllik faiz dərəcəsi", "27%, 28%, 29%", True),
        ("Validity", "5 years", True),  # other rows are not judged
        ("Cashback", "Up to 10 categories", True),
    ],
)
def test_a_price_must_be_an_amount(
    attribute: str, cell: str, kept: bool, evidence: CardEvidence
) -> None:
    text = _table({"attribute": attribute, "card_1": f"{cell} [1]", "card_2": None})
    [row] = RowReader(evidence, "en").feed(text)
    assert row.cells[0].text == (cell if kept else "Not found in the uploaded data")


def test_a_row_nobody_asked_for_is_left_out_when_no_card_has_a_value(
    evidence: CardEvidence,
) -> None:
    text = _table(
        {"attribute": "Rate", "card_1": "22% [1]", "card_2": None},
        {"attribute": "Lounge", "card_1": None, "card_2": None},
    )
    rows = RowReader(evidence, "en", skip_unknown=True).feed(text)
    assert [row.attribute for row in rows] == ["Rate"]
    assert len(RowReader(evidence, "en").feed(text)) == 2  # asked for: shown as unknown


def test_a_comparison_that_names_nothing_asks_for_the_standard_rows(
    evidence: CardEvidence,
) -> None:
    prompt = comparison_prompt("Compare", [], evidence, "en", "en")
    assert (
        "Requested attributes: Price / service fee; Credit limit; Annual interest rate;" in prompt
    )
    named = comparison_prompt("Compare", ["Lounge"], evidence, "en", "en")
    assert "Requested attributes: Lounge\n" in named
    assert len({len(rows) for rows in STANDARD_ROWS.values()}) == 1
