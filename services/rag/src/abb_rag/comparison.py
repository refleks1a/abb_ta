"""Compare cards side by side, each value checked against that card's own pages.

Every card is searched on its own, so a card with much text cannot crowd out another. The
model writes the table as JSON that OpenAI holds to a schema, so no row can be malformed or
short of a cell, and each row is shown as soon as it is written. A cell counts only when it
cites a source of its own card; any other is replaced by a fixed sentence saying the
uploaded data does not state it.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.chat import (
    ComparedCard,
    ComparisonCell,
    ComparisonEvent,
    RowEvent,
    Source,
)
from abb_rag.answer_model import JsonSchema
from abb_rag.cards import MAIN_LANGUAGE, Card, key_passages
from abb_rag.guardrails import NOT_STATED, Language
from abb_rag.prompts import answer_in, cited_numbers, sources_text, without_citations
from abb_rag.retrieval import as_source, merged, nearest

TABLES_PER_PAGE = 2  # a card page's summary and its tariffs
CLOSEST_PER_CARD = 4
MAX_ATTRIBUTES = 12
# The rows of a comparison that names none. Left to choose, the model sometimes forgot the
# interest rate. A row that no card has a value for is then left out.
STANDARD_ROWS: dict[Language, tuple[str, ...]] = {
    "az": (
        "Qiymət / xidmət haqqı",
        "Kredit limiti",
        "İllik faiz dərəcəsi",
        "Güzəşt müddəti",
        "Taksit",
        "Nağdlaşdırma komissiyası",
        "Keşbek və bonuslar",
        "Kartın etibarlılıq müddəti",
    ),
    "en": (
        "Price / service fee",
        "Credit limit",
        "Annual interest rate",
        "Grace period",
        "Installments",
        "Cash withdrawal fee",
        "Cashback and bonuses",
        "Card validity",
    ),
    "ru": (
        "Стоимость / обслуживание",
        "Кредитный лимит",
        "Годовая процентная ставка",
        "Льготный период",
        "Рассрочка",
        "Комиссия за снятие наличных",
        "Кэшбэк и бонусы",
        "Срок действия карты",
    ),
}
# A whole cell that only says the value is missing; it may even cite where it is missing.
_ABSENT = re.compile(
    r"(not (stated|specified|mentioned|found|available|listed|provided)|n/?a|null|[-–—]"
    r"|göstərilməyib|göstərilmir|qeyd (olunmayıb|edilməyib)|yoxdur|məlumat yoxdur"
    r"|не указан[аоы]?|не найден[аоы]?|нет данных)[.]?",
    re.IGNORECASE,
)

_INTEREST = re.compile(r"\binterest rate|\bapr\b|\bfaiz (?:dərəcə|stavka)|процентн\w* ставк", re.I)
_PRICE = re.compile(
    r"\b(?:price|cost|fee|fees|commission)\b|qiymət|haqqı|komissiya|стоимость|\bцена|комисси|\bплата",
    re.I,
)
_MONEY = re.compile(r"[₼$€£%]|\b(?:azn|usd|eur|gbp|manat|manats)\b|манат", re.I)
_FREE = re.compile(
    r"\bfree\b|\bno (?:fee|commission|charge)|without (?:a )?(?:fee|commission)|\b0\b"
    r"|pulsuz|ödənişsiz|komissiyasız|faizsiz|бесплатн|без комисси|беспроцентн",
    re.I,
)


@dataclass(frozen=True)
class CardEvidence:
    """The numbered sources of each compared card."""

    cards: list[Card]
    by_card: list[list[Source]]

    @property
    def sources(self) -> list[Source]:
        return [source for sources in self.by_card for source in sources]

    def opening(self, language: Language) -> ComparisonEvent:
        return ComparisonEvent(
            cards=[ComparedCard(card_id=c.card_id, name=c.name(language)) for c in self.cards]
        )


async def gather_evidence(
    session: AsyncSession,
    dataset_id: UUID,
    cards: list[Card],
    vector: list[float],
    language: Language,
) -> CardEvidence:
    """For each card: the summary and tariffs of its page in two languages, then the passages
    of those pages closest to `vector`. The second language is Azerbaijani, or English for an
    Azerbaijani question: versions label the same term differently, and one may be clearer
    (Platinum's yearly fee is "Komissiya" in Azerbaijani, "Service fee" in English)."""
    languages = (language, MAIN_LANGUAGE if language != MAIN_LANGUAGE else "en")
    pages = [card.page_ids(languages) for card in cards]
    tables = await key_passages(session, [id_ for ids in pages for id_ in ids], TABLES_PER_PAGE)
    by_card: list[list[Source]] = []
    used = 0
    for page_ids in pages:
        own = [
            as_source(passage, page, 1, 1.0)
            for page_id in page_ids
            for passage, page in tables.get(page_id, [])
        ]
        closest = await nearest(session, dataset_id, vector, CLOSEST_PER_CARD, page_ids)
        chosen = merged(merged([], own), closest)
        by_card.append(
            [source.model_copy(update={"number": source.number + used}) for source in chosen]
        )
        used += len(chosen)
    return CardEvidence(cards, by_card)


def comparison_prompt(
    question: str,
    attributes: Sequence[str],
    evidence: CardEvidence,
    language: Language,
    shown_language: Language | None,
) -> str:
    """The sources grouped by card, what to compare, and the language to write in."""
    groups = [
        f"Card {index}: {card.name(language)}\n\n{sources_text(sources)}"
        for index, (card, sources) in enumerate(
            zip(evidence.cards, evidence.by_card, strict=True), 1
        )
    ]
    wanted = "; ".join(attributes[:MAX_ATTRIBUTES] or STANDARD_ROWS[language])
    names = ", ".join(card.name(language) for card in evidence.cards)
    count = f"The table compares {len(evidence.cards)} cards, one cell each: {names}"
    asked = f"Question: {question}\n{answer_in(shown_language)}"
    return "\n\n".join([*groups, count, f"Requested attributes: {wanted}", asked])


def table_schema(cards: int) -> JsonSchema:
    """The table as the model must write it. A named field per card, rather than a list,
    makes every row hold exactly one cell for each."""
    columns = [f"card_{number}" for number in range(1, cards + 1)]
    row = {
        "type": "object",
        "additionalProperties": False,
        "required": ["attribute", *columns],
        "properties": {
            "attribute": {"type": "string"},
            **{column: {"type": ["string", "null"]} for column in columns},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["rows"],
        "properties": {"rows": {"type": "array", "items": row}},
    }


def checked_row(data: object, evidence: CardEvidence, language: Language) -> RowEvent | None:
    """One row the model wrote, each cell checked; None when it names no attribute."""
    if not isinstance(data, dict):
        return None
    attribute = data.get("attribute")
    if not isinstance(attribute, str) or not attribute.strip():
        return None
    return RowEvent(
        attribute=attribute.strip(),
        cells=[
            _checked(attribute, data.get(f"card_{number}"), sources, language)
            for number, sources in enumerate(evidence.by_card, 1)
        ],
    )


def _checked(
    attribute: str, cell: object, sources: Sequence[Source], language: Language
) -> ComparisonCell:
    own = {source.number: source.passage_id for source in sources}
    text = cell if isinstance(cell, str) else ""
    cited = [own[number] for number in cited_numbers(text, max(own, default=0)) if number in own]
    value = without_citations(text)
    if not cited or not value or _ABSENT.fullmatch(value) or not _fits(attribute, value):
        return ComparisonCell(text=NOT_STATED[language], cited_passage_ids=[])
    return ComparisonCell(text=value, cited_passage_ids=cited)


def _fits(attribute: str, value: str) -> bool:
    """Whether the value can be what the row is about: a price or fee has an amount, a
    percentage or "free", an interest rate a percentage. Without a price in its sources, the
    model once in two tables gave "Terms: 5 years" as one."""
    if _INTEREST.search(attribute):
        return "%" in value or _FREE.search(value) is not None
    if _PRICE.search(attribute):
        return _MONEY.search(value) is not None or _FREE.search(value) is not None
    return True


class RowReader:
    """Turns the streamed `{"rows": [...]}` into checked rows, each as soon as it closes."""

    def __init__(
        self, evidence: CardEvidence, language: Language, skip_unknown: bool = False
    ) -> None:
        """`skip_unknown` leaves out rows without any value, when nobody asked for them."""
        self.evidence = evidence
        self.language = language
        self.skip_unknown = skip_unknown
        self._pending = ""
        self._in_rows = False
        self._decoder = json.JSONDecoder()

    def feed(self, piece: str) -> list[RowEvent]:
        self._pending += piece
        if not self._in_rows:
            _, opened, rest = self._pending.partition("[")
            if not opened:
                return []
            self._in_rows, self._pending = True, rest
        rows = []
        while "}" in self._pending:
            self._pending = self._pending.lstrip(" \t\r\n,")
            try:
                data, end = self._decoder.raw_decode(self._pending)
            except ValueError:  # the row is not finished, or the list has ended
                break
            self._pending = self._pending[end:]
            row = checked_row(data, self.evidence, self.language)
            if row is None:
                continue
            if self.skip_unknown and not any(cell.cited_passage_ids for cell in row.cells):
                continue
            rows.append(row)
        return rows
