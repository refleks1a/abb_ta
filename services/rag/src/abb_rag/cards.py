"""The bank's personal cards, read from their own pages in a snapshot.

The site keeps one page per card under `/ferdi/kartlar/`, at the same path in every
language. That path identifies the card, so its Azerbaijani, English and Russian names all
lead to the same pages.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from abb_contracts.snapshots import CardSummary, CardType, PassageType
from abb_rag.models import Page, Passage

_CARD_PATH = re.compile(r"/ferdi/kartlar/((?:(kredit|debet)-kartlari/)?([^/?#]+))/?$")
_WORDS = re.compile(r"[^\W\d_]+")
_INDEX_PAGES = {"kredit-kartlari", "debet-kartlari"}
_TYPES = {"kredit": CardType.CREDIT, "debet": CardType.DEBIT}
MAIN_LANGUAGE = "az"  # the most complete pages


@dataclass(frozen=True)
class Card:
    card_id: str
    card_type: CardType
    titles: dict[str, str] = field(default_factory=dict)
    pages: dict[str, UUID] = field(default_factory=dict)

    def name(self, language: str) -> str:
        fallback = self.titles.get(MAIN_LANGUAGE) or next(iter(self.titles.values()))
        return self.titles.get(language, fallback)

    @property
    def known_as(self) -> set[str]:
        return {title.casefold() for title in self.titles.values()}

    def page_ids(self, languages: Iterable[str]) -> list[UUID]:
        """The card's pages in these languages, in that order, without repeats."""
        return [self.pages[code] for code in dict.fromkeys(languages) if code in self.pages]

    def summary(self, language: str) -> CardSummary:
        return CardSummary(card_id=self.card_id, name=self.name(language), card_type=self.card_type)


@dataclass(frozen=True)
class CardCatalog:
    cards: tuple[Card, ...] = ()

    def by_id(self, card_id: str) -> Card | None:
        return next((card for card in self.cards if card.card_id == card_id), None)

    def by_name(self, name: str, language: str) -> Card | None:
        """The card with this exact name in `language`; the model picks from these names."""
        wanted = name.strip().casefold()
        return next((card for card in self.cards if card.name(language).casefold() == wanted), None)

    def without_names(self, text: str) -> str:
        """`text` without the words of card names, which say nothing about its language:
        "Qarabağ" and "TamGənc" stand in English questions too."""
        names = {word for card in self.cards for word in _WORDS.findall(card.name("en").casefold())}
        return " ".join(word for word in _WORDS.findall(text) if word.casefold() not in names)

    def names(self, language: str) -> list[str]:
        return list(dict.fromkeys(card.name(language) for card in self.cards))

    def all_names(self) -> set[str]:
        """Every card's names in every language, in lower case."""
        return {title for card in self.cards for title in card.known_as}

    def like(self, name: str) -> list[Card]:
        """The cards whose name in any language contains `name`, or is contained in it:
        "TamKart Gold" finds TamKart Gold Credit, "TamKart Platinum" finds two."""
        wanted = " ".join(name.split()).casefold()
        return [
            card
            for card in self.cards
            if any(wanted in title or title in wanted for title in card.known_as)
        ]

    def of_type(self, card_type: CardType | None) -> list[Card]:
        return [card for card in self.cards if card_type in (None, card.card_type)]


async def load_catalog(session: AsyncSession, dataset_id: UUID) -> CardCatalog:
    """Every personal card of the snapshot, credit cards first, then by name."""
    rows = await session.execute(
        select(Page.id, Page.url, Page.title, Page.language).where(
            Page.dataset_id == dataset_id, Page.url.like("%/ferdi/kartlar/%")
        )
    )
    return build_catalog((row.id, row.url, row.title, row.language) for row in rows)


def build_catalog(pages: Iterable[tuple[UUID, str, str, str]]) -> CardCatalog:
    """Group (id, URL, title, language) pages into cards. A page outside the credit and
    debit sections counts as a debit card, unless it repeats a card that has its own page
    in one of them (the site serves one AZAL card at two addresses)."""
    found: dict[str, Card] = {}
    unsorted: set[str] = set()
    for page_id, url, title, language in pages:
        match = _CARD_PATH.search(url)
        if match is None or match.group(3) in _INDEX_PAGES:
            continue
        card_id, section = match.group(1), match.group(2)
        if section is None:
            unsorted.add(card_id)
        card = found.setdefault(card_id, Card(card_id, _TYPES.get(section, CardType.DEBIT)))
        card.titles[language] = title
        card.pages[language] = page_id
    named = {
        title.casefold()
        for card_id, card in found.items()
        if card_id not in unsorted
        for title in card.titles.values()
    }
    kept = [
        card
        for card_id, card in found.items()
        if card_id not in unsorted
        or not any(title.casefold() in named for title in card.titles.values())
    ]
    kept.sort(key=lambda card: (card.card_type, card.name(MAIN_LANGUAGE).casefold()))
    return CardCatalog(tuple(kept))


async def key_passages(
    session: AsyncSession, page_ids: Sequence[UUID], tables: int
) -> dict[UUID, list[tuple[Passage, Page]]]:
    """For each page, its first `tables` tables (the summary, then the tariffs), or its
    opening passage when the page has none."""
    if not page_ids:
        return {}
    rows = await session.execute(
        select(Passage, Page)
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.page_id.in_(page_ids))
        .options(defer(Passage.embedding), defer(Passage.lexical), defer(Page.blocks))
        .order_by(Passage.page_id, Passage.position)
    )
    by_page: dict[UUID, list[tuple[Passage, Page]]] = {}
    for passage, page in rows:
        by_page.setdefault(page.id, []).append((passage, page))
    return {
        page_id: (
            [row for row in found if row[0].passage_type == PassageType.TABLE][:tables] or found[:1]
        )
        for page_id, found in by_page.items()
    }
