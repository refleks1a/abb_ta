"""Compare cards side by side, each value checked against that card's own pages.

Every card is searched on its own, so a card with much text cannot crowd out another. The
model writes one JSON object per line, one line per attribute, so rows can be shown as they
arrive. A cell counts only when it cites a source of its own card; any other cell is
replaced by a fixed sentence saying the uploaded data does not state it.
"""

import json
import logging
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
from abb_rag.cards import MAIN_LANGUAGE, Card, key_passages
from abb_rag.guardrails import NOT_STATED, Language
from abb_rag.prompts import answer_in, cited_numbers, sources_text, without_citations
from abb_rag.retrieval import as_source, merged, nearest

log = logging.getLogger(__name__)

TABLES_PER_PAGE = 2  # a card page's summary and its tariffs
CLOSEST_PER_CARD = 4
MAX_ATTRIBUTES = 12
# A whole cell that only says the value is missing; it may even cite where it is missing.
_ABSENT = re.compile(
    r"(not (stated|specified|mentioned|found|available|listed|provided)|n/?a|null|[-–—]"
    r"|göstərilməyib|göstərilmir|qeyd (olunmayıb|edilməyib)|yoxdur|məlumat yoxdur"
    r"|не указан[аоы]?|не найден[аоы]?|нет данных)[.]?",
    re.IGNORECASE,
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
    """For each card: the summary and tariffs of its page in `language` and in Azerbaijani,
    then the passages of those pages closest to `vector`."""
    languages = (language, MAIN_LANGUAGE)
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
    wanted = "; ".join(attributes[:MAX_ATTRIBUTES]) or "(none named)"
    asked = f"Requested attributes: {wanted}\n\nQuestion: {question}\n{answer_in(shown_language)}"
    return "\n\n".join([*groups, asked])


def parse_row(line: str, evidence: CardEvidence, language: Language) -> RowEvent | None:
    """One line of the model's output as a checked row, or None when it is not a row."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    attribute, cells = data.get("attribute"), data.get("cells")
    if not isinstance(attribute, str) or not attribute.strip():
        return None
    if not isinstance(cells, list) or len(cells) != len(evidence.cards):
        return None
    return RowEvent(
        attribute=attribute.strip(),
        cells=[
            _checked(cell, sources, language)
            for cell, sources in zip(cells, evidence.by_card, strict=True)
        ],
    )


def _checked(cell: object, sources: Sequence[Source], language: Language) -> ComparisonCell:
    own = {source.number: source.passage_id for source in sources}
    text = cell if isinstance(cell, str) else ""
    cited = [own[number] for number in cited_numbers(text, max(own, default=0)) if number in own]
    value = without_citations(text)
    if not cited or not value or _ABSENT.fullmatch(value):
        return ComparisonCell(text=NOT_STATED[language], cited_passage_ids=[])
    return ComparisonCell(text=value, cited_passage_ids=cited)


class RowReader:
    """Turns streamed text into rows, one per finished line."""

    def __init__(self, evidence: CardEvidence, language: Language) -> None:
        self.evidence = evidence
        self.language = language
        self._pending = ""

    def feed(self, piece: str) -> list[RowEvent]:
        *lines, self._pending = (self._pending + piece).split("\n")
        return self._rows(lines)

    def finish(self) -> list[RowEvent]:
        lines, self._pending = [self._pending], ""
        return self._rows(lines)

    def _rows(self, lines: list[str]) -> list[RowEvent]:
        rows = []
        for line in filter(None, (line.strip() for line in lines)):
            row = parse_row(line, self.evidence, self.language)
            if row is None:  # a code fence or a cut-off line; the log keeps no text
                log.warning("skipped a comparison line that is not a row")
            else:
                rows.append(row)
        return rows
