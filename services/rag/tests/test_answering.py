"""Citations are mapped to the sources that were sent; the prompt numbers sources in order."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from abb_contracts.chat import Source
from abb_contracts.snapshots import PassageType
from abb_rag.answering import build_prompt, cited_numbers
from abb_rag.guardrails import language_of


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Komissiya 2,5% [1]. Debet üzrə pulsuz [2].", [1, 2]),
        ("Both [2][1] and again [1].", [2, 1]),
        ("Grouped [1, 3] and [2; 3].", [1, 3, 2]),
        ("Never sent [9], zero [0], and a year [2026].", []),
        ("The uploaded ABB data does not contain this information.", []),
    ],
)
def test_cited_numbers(text: str, expected: list[int]) -> None:
    assert cited_numbers(text, available=3) == expected


def test_prompt_numbers_sources_with_their_place_and_date() -> None:
    source = Source(
        passage_id=uuid4(),
        dataset_id=uuid4(),
        passage_type=PassageType.TABLE,
        heading_path=["Sizin üçün vacib", "Tariflər"],
        text="Komissiya: Kredit üzrə - 2,5% (min. 2 AZN)",
        page_url="https://abb-bank.az/ferdi/kartlar/tamkart",
        page_title="TamKart Classic",
        language="az",
        collected_at=datetime(2026, 12, 20, tzinfo=UTC),
        number=1,
        score=0.74,
    )
    prompt = build_prompt("Komissiya nə qədərdir?", [source])
    assert prompt.startswith(
        "Sources:\n\n[1] TamKart Classic > Sizin üçün vacib > Tariflər\n"
        "(language: az; collected 2026-12-20)\nKomissiya: Kredit üzrə - 2,5% (min. 2 AZN)"
    )
    assert prompt.endswith("\n\nQuestion: Komissiya nə qədərdir?")
    assert "(no sources were found)" in build_prompt("?", [])


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Kredit kartında komissiya nə qədərdir?", "az"),
        ("SWIFT kodu nedir?", "az"),  # Azerbaijani without its letters, by its words
        ("What is the SWIFT code?", "en"),
        ("What is the fee?", "en"),
        ("Какая комиссия по карте?", "ru"),
        ("Комиссия по TamKart Classic Visa: 2,5%", "ru"),  # Latin product names, still Russian
        ("12345", "en"),
    ],
)
def test_language_of(text: str, language: str) -> None:
    assert language_of(text) == language
