"""Citations are mapped to the sources that were sent; the prompt numbers sources in order."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from abb_contracts.chat import AnswerRequest, PastTurn, Source
from abb_contracts.snapshots import CardType, PassageType
from abb_rag.answering import reply_language
from abb_rag.cards import Card, CardCatalog
from abb_rag.guardrails import language_of
from abb_rag.prompts import build_prompt, cited_numbers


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
    assert prompt.endswith(
        "\nQuestion: Komissiya nə qədərdir?\nAnswer in the language of the question."
    )
    assert "(no sources were found)" in build_prompt("?", [])


def test_prompt_shows_earlier_turns_without_their_citation_numbers() -> None:
    history = [
        PastTurn(question="TamKart Gold?", answer="İllik 30 AZN [1], keşbek 5% [2, 3]."),
        PastTurn(question="Its fee?", answer="Which card do you mean?", options=["Gold", "Max"]),
    ]
    prompt = build_prompt("Gold", [], history)
    assert prompt.startswith(
        "Conversation so far:\nUser: TamKart Gold?\nAssistant: İllik 30 AZN , keşbek 5% ."
    )
    assert "Assistant: Which card do you mean? (Gold / Max)\n\nSources:" in prompt


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Kredit kartında komissiya nə qədərdir?", "az"),
        ("SWIFT kodu nedir?", "az"),  # Azerbaijani without its letters, by its words
        ("Ipoteka kreditinin maksimum muddeti ne qederdir?", "az"),
        ("What is the SWIFT code?", "en"),
        ("What is the fee?", "en"),
        ("Какая комиссия по карте?", "ru"),
        ("Комиссия по TamKart Classic Visa: 2,5%", "ru"),  # Latin product names, still Russian
        ("12345", "en"),
        # Names keep their Azerbaijani letters in English questions.
        ("What is the address of the Nərimanov branch?", "en"),
        ("Who is Abbas İbrahimov?", "en"),
        ("The Nərimanov branch is at 42 Ağa Nemətulla Street, Baku.", "en"),
        ("Gənclik?", "az"),
        ("What is the interest rate of TamKart Gold Kredit?", "en"),
        ("“Pay the world” kampaniyası nədir və necə qoşulmaq olar?", "az"),
        ("Can I get a kredit?", "en"),
    ],
)
def test_language_of(text: str, language: str) -> None:
    assert language_of(text) == language


CATALOG = CardCatalog(
    (
        Card("a", CardType.DEBIT, {"az": "ABB-Qarabağ FK", "en": "ABB-Qarabağ FC"}),
        Card("b", CardType.CREDIT, {"az": "TamKart Gold Kredit", "en": "TamKart Gold Credit"}),
    )
)


@pytest.mark.parametrize(
    ("question", "earlier", "language"),
    [
        ("What does the Qarabağ card cost?", None, "en"),  # the ğ belongs to the name
        ("Qarabağ kartı neçəyədir?", None, "az"),
        ("Сколько стоит ABB-Qarabağ FC?", None, "ru"),
        ("TamKart Gold", "Bəs onun keşbeki?", "az"),  # a name continues the conversation
        ("TamKart Gold?", None, None),  # nothing to go by: the model decides
        ("limit nedi", None, None),
        ("cashback?", "TamKart Max kartının güzəşt müddəti nə qədərdir?", "az"),
        ("Xırdalan", "Where is the nearest ATM?", "en"),  # an answer to "where?"
        ("Yasamalda bəs?", "Where is the nearest ATM?", "az"),
        ("What about cashback?", "TamKart Max kartının güzəşt müddəti nə qədərdir?", "en"),
    ],
)
def test_the_reply_language_ignores_card_names(
    question: str, earlier: str | None, language: str | None
) -> None:
    history = [PastTurn(question=earlier, answer="?")] if earlier else []
    request = AnswerRequest(dataset_id=uuid4(), question=question, history=history)
    assert reply_language(request, CATALOG) == language
