"""Split exported pages and service points into passages: the units that are embedded,
searched, and cited.

- **Prose** (paragraphs, lists) is grouped within a section and split at heading
  boundaries. A section smaller than `MIN_CHARS` absorbs its subsections, whose headings
  stay in the text, so a two-line tab does not become a passage of its own. A section
  longer than `MAX_CHARS` is split between paragraphs or list items, and the next passage
  repeats the end of the previous one (`OVERLAP_CHARS`).
- **FAQ** pairs stay whole: one question with its answer.
- **Tables and terms** (label/value tariff rows) are split by row groups, and every group
  repeats the caption, the header rows, and the footnotes, so "1 AZN" keeps "domestic ATMs
  only" in every passage that shows it.
- **Service points** become one short passage each, so "Gənclik Mall bankomatı" can be
  found by search. Distance questions use the structured records instead.

Sizes are in characters. text-embedding-3-small tokenizes Azerbaijani and Russian at
roughly three characters per token, so `MAX_CHARS` is about 500 tokens, the top of the
350–500 target (ARCHITECTURE.md).
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from abb_contracts.export import (
    FaqBlock,
    HeadingBlock,
    ListBlock,
    Page,
    ParagraphBlock,
    ServicePoint,
    ServicePointKind,
    TableBlock,
    TermsBlock,
)
from abb_contracts.snapshots import PassageType

CHUNKER_VERSION = "4"
MAX_CHARS = 1500
MIN_CHARS = 450
OVERLAP_CHARS = 150
MIN_ROW_ROOM = 400  # body text per table passage when caption and header are very long
CONTEXT_CHARS = 300  # longest caption, header row or footnote repeated in every row group
_SENTENCE_END = re.compile(r"(?<=[.!?…:;])\s+")


@dataclass(frozen=True)
class Chunk:
    position: int
    block_start: int
    block_end: int
    heading_path: tuple[str, ...]
    passage_type: PassageType
    text: str
    embedding_input: str


@dataclass
class _Unit:
    block: int
    text: str


@dataclass
class _Prose:
    """Prose being collected for one passage."""

    path: tuple[str, ...] = ()
    units: list[_Unit] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(len(unit.text) + 1 for unit in self.units)


def chunk_page(page: Page) -> list[Chunk]:
    return _number(_PageChunker(page).run(), page.title)


def chunk_service_point(point: ServicePoint, page_title: str) -> Chunk:
    labels = _POINT_LABELS.get(point.language, _POINT_LABELS["en"])
    lines = [f"{labels[point.kind]}: {point.name}"]
    if point.address:
        lines.append(f"{labels['address']}: {point.address}")
    if point.opening_hours:
        lines.append(f"{labels['hours']}: {'; '.join(point.opening_hours)}")
    if point.metro_stations:
        lines.append(f"{labels['metro']}: {', '.join(point.metro_stations)}")
    if point.features:
        lines.append(f"{labels['features']}: {', '.join(point.features)}")
    if point.phones:
        lines.append(f"{labels['phones']}: {', '.join(point.phones)}")
    text = "\n".join(lines)
    path = (str(labels[point.kind]),)
    return Chunk(0, -1, -1, path, PassageType.SERVICE_POINT, text, _input(page_title, path, text))


class _PageChunker:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.headings: list[tuple[int, str]] = []
        self.prose = _Prose()
        self.chunks: list[Chunk] = []

    @property
    def path(self) -> tuple[str, ...]:
        return tuple(text for _, text in self.headings)

    def run(self) -> list[Chunk]:
        for index, block in enumerate(self.page.blocks):
            if isinstance(block, HeadingBlock):
                self._heading(index, block)
            elif isinstance(block, ParagraphBlock):
                for piece in _split_long(block.text):
                    self._add(_Unit(index, piece))
            elif isinstance(block, ListBlock):
                for number, item in enumerate(block.items, 1):
                    marker = f"{number}." if block.ordered else "-"
                    for piece in _split_long(f"{marker} {item}"):
                        self._add(_Unit(index, piece))
            elif isinstance(block, FaqBlock):
                self._flush()
                self._faq(index, block)
            elif isinstance(block, TableBlock):
                self._flush()
                header = [_row(row) for row in block.rows[: block.header_rows]]
                body = [_row(row) for row in block.rows[block.header_rows :]]
                self._rows(index, block.caption, header, body, block.footnotes)
            elif isinstance(block, TermsBlock):
                self._flush()
                rows = [_term(item.label, item.value) for item in block.items]
                self._rows(index, block.caption, [], rows, [])
        self._flush()
        return self.chunks

    def _heading(self, index: int, block: HeadingBlock) -> None:
        if block.level == 1 and block.text == self.page.title:
            return  # the page title is already in every embedding input
        while self.headings and self.headings[-1][0] >= block.level:
            self.headings.pop()
        self.headings.append((block.level, block.text))
        subsection = len(self.path) > len(self.prose.path) and self.path[
            : len(self.prose.path)
        ] == (self.prose.path)
        if self.prose.units and (self.prose.size >= MIN_CHARS or not subsection):
            self._flush()
        if self.prose.units:  # a small section absorbs its subsection; keep the heading
            self.prose.units.append(_Unit(index, block.text))

    def _add(self, unit: _Unit) -> None:
        if not self.prose.units:
            self.prose.path = self.path
        elif self.prose.size + len(unit.text) > MAX_CHARS:
            carried = _overlap(self.prose.units[-1])
            self._flush()
            self.prose.path = self.path
            if carried:
                self.prose.units.append(carried)
        self.prose.units.append(unit)

    def _flush(self) -> None:
        if self.prose.units:
            units = self.prose.units
            text = "\n".join(unit.text for unit in units)
            self._emit(units[0].block, units[-1].block, self.prose.path, PassageType.PROSE, text)
        self.prose = _Prose()

    def _faq(self, index: int, block: FaqBlock) -> None:
        answers = _split_long(block.answer, MAX_CHARS - len(block.question))
        for answer in answers:
            self._emit(index, index, self.path, PassageType.FAQ, f"{block.question}\n{answer}")

    def _rows(
        self,
        index: int,
        caption: str | None,
        header: list[str],
        body: list[str],
        footnotes: list[str],
    ) -> None:
        """Row groups that each repeat the caption, header rows, and footnotes. A context line
        longer than `CONTEXT_CHARS` (in PDFs, often a clause mistaken for a header) is kept
        whole once, as the first or last row, and repeated only in short form."""
        top: list[str] = []
        lead: list[str] = []
        for line in filter(None, [caption, *header]):
            if len(line) > CONTEXT_CHARS:
                lead.append(line)
                line = _shorten(line)
            top.append(line)
        bottom = [note for note in footnotes if note and len(note) <= CONTEXT_CHARS]
        body = [*lead, *body, *(note for note in footnotes if len(note) > CONTEXT_CHARS)]
        fixed = sum(len(line) + 1 for line in top + bottom)
        room = max(MAX_CHARS - fixed, MIN_ROW_ROOM)
        group: list[str] = []
        for row in body:
            for piece in _split_long(row, room):  # a row longer than the room is cut too
                if group and fixed + sum(len(r) + 1 for r in group) + len(piece) > MAX_CHARS:
                    self._emit_rows(index, top, group, bottom)
                    group = []
                group.append(piece)
        self._emit_rows(index, top, group, bottom)

    def _emit_rows(self, index: int, top: list[str], rows: list[str], bottom: list[str]) -> None:
        text = "\n".join(line for line in [*top, *rows, *bottom] if line)
        if text:
            self._emit(index, index, self.path, PassageType.TABLE, text)

    def _emit(
        self, start: int, end: int, path: tuple[str, ...], kind: PassageType, text: str
    ) -> None:
        # Text with no letters at all (PDF chart labels, page numbers) answers nothing, yet
        # its embedding input carries the page title and would compete for search slots.
        if any(char.isalpha() for char in text):
            self.chunks.append(Chunk(0, start, end, path, kind, text, ""))


def _number(chunks: list[Chunk], title: str) -> list[Chunk]:
    return [
        Chunk(
            position,
            chunk.block_start,
            chunk.block_end,
            chunk.heading_path,
            chunk.passage_type,
            chunk.text,
            _input(title, chunk.heading_path, chunk.text),
        )
        for position, chunk in enumerate(chunks)
    ]


def _input(title: str, path: tuple[str, ...], text: str) -> str:
    """What is embedded: the page title and section path give a short passage its subject
    ("Komissiya: 2,5%" means nothing without "TamKart Classic > Tariflər")."""
    context = [title, " > ".join(path)] if path else [title]
    return "\n".join([*context, "", text])


def _row(cells: list[str]) -> str:
    return " | ".join(cell.strip() for cell in cells)


def _term(label: str, value: str) -> str:
    value = value.strip().replace("\n", "\n  ")
    return f"{label}: {value}" if label else value


def _shorten(text: str, limit: int = CONTEXT_CHARS) -> str:
    cut = text.rfind(" ", 0, limit - 1)
    return text[: cut if cut > 0 else limit - 1].rstrip() + "…"


def _split_long(text: str, limit: int = MAX_CHARS) -> Iterator[str]:
    """A text longer than `limit`, cut between sentences (or words, if it must)."""
    if len(text) <= limit:
        yield text
        return
    piece = ""
    for sentence in _sentences(text, limit):
        if piece and len(piece) + 1 + len(sentence) > limit:
            yield piece
            piece = ""
        piece = f"{piece} {sentence}" if piece else sentence
    if piece:
        yield piece


def _sentences(text: str, limit: int) -> Iterator[str]:
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            yield sentence[:cut]
            sentence = sentence[cut:].lstrip()
        if sentence:
            yield sentence


def _overlap(unit: _Unit) -> _Unit | None:
    """The end of the previous passage, carried into the next: the last sentences of its
    last unit, up to `OVERLAP_CHARS`."""
    carried = ""
    for sentence in reversed(_SENTENCE_END.split(unit.text)):
        if len(carried) + len(sentence) + 1 > OVERLAP_CHARS:
            break
        carried = f"{sentence} {carried}".strip()
    return _Unit(unit.block, carried) if carried else None


def network_title(kind: ServicePointKind, language: str) -> str:
    """Title for a service-network page (branches, ATMs, ...) that is not in the export: the
    site loads those lists at runtime, so the crawl has no page entry to take a title from."""
    return _NETWORK_TITLES.get(language, _NETWORK_TITLES["en"])[kind]


_NETWORK_TITLES: dict[str, dict[ServicePointKind, str]] = {
    "az": {
        ServicePointKind.BRANCH: "Filiallar",
        ServicePointKind.DEPARTMENT: "Şöbələr",
        ServicePointKind.ATM: "Bankomatlar",
        ServicePointKind.PAYMENT_TERMINAL: "Ödəniş terminalları",
        ServicePointKind.ABROAD_OFFICE: "Xaricdəki nümayəndəliklər",
    },
    "en": {
        ServicePointKind.BRANCH: "Branches",
        ServicePointKind.DEPARTMENT: "Departments",
        ServicePointKind.ATM: "ATMs",
        ServicePointKind.PAYMENT_TERMINAL: "Payment terminals",
        ServicePointKind.ABROAD_OFFICE: "Offices abroad",
    },
    "ru": {
        ServicePointKind.BRANCH: "Филиалы",
        ServicePointKind.DEPARTMENT: "Отделения",
        ServicePointKind.ATM: "Банкоматы",
        ServicePointKind.PAYMENT_TERMINAL: "Платёжные терминалы",
        ServicePointKind.ABROAD_OFFICE: "Представительства за рубежом",
    },
}

_POINT_LABELS: dict[str, dict[str, str]] = {
    "az": {
        ServicePointKind.BRANCH: "Filial",
        ServicePointKind.DEPARTMENT: "Şöbə",
        ServicePointKind.ATM: "Bankomat",
        ServicePointKind.PAYMENT_TERMINAL: "Ödəniş terminalı",
        ServicePointKind.ABROAD_OFFICE: "Xaricdəki nümayəndəlik",
        "address": "Ünvan",
        "hours": "İş saatları",
        "metro": "Metro",
        "features": "Xüsusiyyətlər",
        "phones": "Telefon",
    },
    "en": {
        ServicePointKind.BRANCH: "Branch",
        ServicePointKind.DEPARTMENT: "Department",
        ServicePointKind.ATM: "ATM",
        ServicePointKind.PAYMENT_TERMINAL: "Payment terminal",
        ServicePointKind.ABROAD_OFFICE: "Office abroad",
        "address": "Address",
        "hours": "Opening hours",
        "metro": "Metro",
        "features": "Features",
        "phones": "Phone",
    },
    "ru": {
        ServicePointKind.BRANCH: "Филиал",
        ServicePointKind.DEPARTMENT: "Отделение",
        ServicePointKind.ATM: "Банкомат",
        ServicePointKind.PAYMENT_TERMINAL: "Платёжный терминал",
        ServicePointKind.ABROAD_OFFICE: "Представительство за рубежом",
        "address": "Адрес",
        "hours": "Часы работы",
        "metro": "Метро",
        "features": "Особенности",
        "phones": "Телефон",
    },
}
