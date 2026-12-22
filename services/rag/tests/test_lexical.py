"""Keyword terms: lowered as PostgreSQL lowers them, question words dropped, endings
stripped, matched as prefixes."""

import pytest

from abb_rag.lexical import lower, query_phrases, query_terms
from abb_rag.retrieval import azerbaijani_url


@pytest.mark.parametrize(
    ("question", "terms"),
    [
        ("ABB-nin SWIFT kodu nədir?", ["swift:*", "kodu:*"]),  # every question means ABB
        ("TamKart kartında komissiya?", ["tamkart:*", "kart:*", "komis:*"]),
        ("İPOTEKA kreditinin faiz dərəcəsi", ["ipotek:*", "kredit:*", "faiz:*", "derec:*"]),
        ("Перечислите все кредитные карты", ["кредитн:*", "карт:*"]),
        ("What are the fees for cards?", ["fees:*", "card:*"]),
        ("Bank kodu 805250", ["bank:*", "kodu:*", "805250"]),
        ("Nə? Harada? Who? Где?", []),
    ],
)
def test_query_terms(question: str, terms: list[str]) -> None:
    assert query_terms(question) == terms


def test_adjacent_terms_become_phrases() -> None:
    assert query_phrases("ABB-nin baş ofisi harada yerləşir?") == ["bas:* <-> ofi:*"]
    # Words split by a question word are not a phrase.
    assert query_phrases("kart nədir kredit") == []


@pytest.mark.parametrize(
    ("typed", "plain"),
    [
        ("Bankın VÖEN-i nədir?", "Bankin VOEN-i nedir?"),
        ("İdarə Heyətinin sədri kimdir?", "Idare Heyetinin sedri kimdir?"),
        ("Baş ofis harada yerləşir?", "Bas ofis harada yerlesir?"),
        ("Müddəti nə qədərdir?", "Muddeti ne qederdir?"),
    ],
)
def test_azerbaijani_typed_without_its_letters_gives_the_same_terms(typed: str, plain: str) -> None:
    assert query_terms(typed) == query_terms(plain) != []


def test_terms_are_unique_and_capped() -> None:
    terms = query_terms(" ".join(f"söz{index} söz{index}" for index in range(30)))
    assert len(terms) == 10
    assert len(set(terms)) == 10


def test_dotted_capital_i_lowers_as_postgresql_does() -> None:
    assert lower("İSTİQRAZ Işıq") == "istiqraz işıq"  # not "i̇sti̇qraz", with combining dots


@pytest.mark.parametrize(
    ("url", "azerbaijani"),
    [
        (
            "https://abb-bank.az/en/ferdi/kartlar/tamkart",
            "https://abb-bank.az/ferdi/kartlar/tamkart",
        ),
        ("https://abb-bank.az/ru/ferdi", "https://abb-bank.az/ferdi"),
        ("https://abb-bank.az/ru", "https://abb-bank.az"),
        ("https://abb-bank.az/ferdi/kartlar/tamkart", None),
        ("https://abb-bank.az/english-courses", None),
    ],
)
def test_azerbaijani_url(url: str, azerbaijani: str | None) -> None:
    assert azerbaijani_url(url) == azerbaijani
