"""Card pages are grouped into cards, and comparison rows are read and checked."""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from abb_contracts.chat import Source
from abb_contracts.snapshots import CardType, PassageType
from abb_rag.cards import Card, build_catalog
from abb_rag.comparison import CardEvidence, RowReader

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


def test_rows_are_read_as_their_lines_finish(evidence: CardEvidence) -> None:
    reader = RowReader(evidence, "az")
    assert reader.feed('{"attribute": "Faiz", "cells": ["22% [1]",') == []
    [row] = reader.feed(' "27% [3]"]}\n{"attr')
    assert [cell.text for cell in row.cells] == ["22%", "27%"]
    [last] = (
        reader.feed('ibute": "Limit", "cells": ["30 000 AZN [2, 1]", null]}') or reader.finish()
    )
    assert last.cells[0].cited_passage_ids == [
        evidence.by_card[0][1].passage_id,
        evidence.by_card[0][0].passage_id,
    ]
    assert last.cells[1].text == "Yüklənmiş məlumatlarda tapılmadı"


@pytest.mark.parametrize(
    "line",
    [
        "```json",
        "[1, 2]",
        '{"attribute": "Faiz", "cells": ["22% [1]"]}',  # a cell short
        '{"attribute": "", "cells": ["22% [1]", null]}',
        '{"attribute": "Faiz", "cells": "22%"}',
        '{"attribute": "Faiz", "cells": ["22',
    ],
)
def test_lines_that_are_not_rows_are_skipped(line: str, evidence: CardEvidence) -> None:
    assert RowReader(evidence, "en").feed(line + "\n") == []


@pytest.mark.parametrize(
    "cell", ["27%", "27% [1]", "[3]", "27% [9]", 27, "Not stated [3]", "Не указано. [3]"]
)
def test_a_cell_without_a_source_of_its_own_card_is_unknown(
    cell: object, evidence: CardEvidence
) -> None:
    line = json.dumps({"attribute": "Rate", "cells": ["22% [1]", cell]})
    [row] = RowReader(evidence, "en").feed(line + "\n")
    assert row.cells[1].text == "Not found in the uploaded data"
    assert row.cells[1].cited_passage_ids == []
