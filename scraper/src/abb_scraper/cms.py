"""Map a page's CMS entry to export blocks.

Component names are codenames ("ui-sections.spain", "hero-sections.thor"), so the mapping
goes by the shape of the data rather than by name:

- `{label, term}` lists become terms blocks (product tariffs);
- `{trigger, content}` string pairs become FAQ blocks;
- `{trigger: [...], content: [...]}` items are tabs: the trigger title is the visible tab
  name, while the item's own `title` is an internal CMS label and is ignored;
- `{title, value}` lists are hero statistics, where `title` holds the value ("5 il pulsuz")
  and `value` the label ("Qiymət");
- lists of `{title, description|subtitle}` cards become list blocks;
- `title` / `description` / `content` / `body` / `subtitle` elsewhere become headings and
  rich text.

Forms, buttons, app banners, media, and CMS bookkeeping fields are skipped, except media
that are documents (report PDFs attached as files), which are recorded as linked documents.

Placeholders the browser fills at runtime are rendered by a `WidgetSource` (widgets.py).
Every component that yields no text is counted in `empty_components`, the census that shows
whether any runtime content is still missing.
"""

import json
from collections import Counter
from collections.abc import Iterator
from typing import Any, Protocol

from abb_contracts.export import (
    Block,
    FaqBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    SourceRef,
    TableBlock,
    Term,
    TermsBlock,
)
from abb_scraper.text import (
    DOCUMENT_EXTENSIONS,
    LinkCollector,
    clean,
    markdown_text,
    rich_text_blocks,
)

SKIPPED_COMPONENT_PREFIXES = ("forms.",)
SKIPPED_COMPONENTS = frozenset(
    {"ui-sections.app-banner", "ui-sections.divider", "ui-sections.career-banner"}
)
RICH_TEXT_KEYS = frozenset({"description", "subtitle", "content", "body", "text", "note", "table"})
HEADING_PARTS = ("heading_before", "heading_gradient", "heading_after")
IGNORED_KEYS = frozenset(
    {
        "id", "documentId", "createdAt", "updatedAt", "publishedAt", "locale", "localizations",
        "seo", "parent", "layout_data", "layout", "theme", "variant", "size", "background",
        "bullet", "tableTheme", "spacing", "icon", "buttons", "button", "slug", "hideHeader",
        "hideFooter", "isPageRatingHidden", "pageRatingTheme", "hasSearchQuery", "isRounded",
        "disabled", "open_new_tab", "is_external_url", "qr_text", "qr_code", "date",
        "visa_reference_id", "title", "__component", *HEADING_PARTS,
    }
)  # fmt: skip
MEDIA_MARKERS = frozenset({"mime", "formats", "default_desktop_img", "mobile_img", "ext"})


def is_media(value: Any) -> bool:
    return isinstance(value, dict) and bool(MEDIA_MARKERS & value.keys())


def is_document_media(value: Any) -> bool:
    """A CMS file field holding a document rather than an image or video."""
    if not is_media(value) or not isinstance(value.get("url"), str):
        return False
    ext = str(value.get("ext") or "").lower()
    mime = str(value.get("mime") or "")
    return ext in DOCUMENT_EXTENSIONS or mime == "application/pdf"


class WidgetSource(Protocol):
    def render(self, component: str, level: int) -> list[Block] | dict[str, Any] | None:
        """Blocks for a runtime-filled component, CMS-shaped data to walk, or None."""
        ...


def heading_of(node: dict[str, Any]) -> str | None:
    title = node.get("title")
    if isinstance(title, str) and clean(title):
        return clean(title)
    parts = [node.get(part) for part in HEADING_PARTS]
    joined = clean("".join(part for part in parts if isinstance(part, str)))
    return joined or None


def _is_term(item: dict[str, Any]) -> bool:
    return isinstance(item.get("label"), str) and isinstance(item.get("term"), str)


def _is_faq(item: dict[str, Any]) -> bool:
    return isinstance(item.get("trigger"), str) and isinstance(item.get("content"), str)


def _is_tab(item: dict[str, Any]) -> bool:
    return isinstance(item.get("trigger"), list) and isinstance(item.get("content"), list)


def _is_statistic(item: dict[str, Any]) -> bool:
    value = item.get("value")
    return (
        isinstance(item.get("title"), str)
        and isinstance(value, str)
        and not value.startswith("spacing-")
        and not any(isinstance(item.get(key), str) for key in RICH_TEXT_KEYS)
    )


def _record_fields(item: dict[str, Any]) -> list[str]:
    """The visible string fields of an untitled record, in CMS schema order."""
    return [
        clean(value)
        for key, value in item.items()
        if key not in IGNORED_KEYS and isinstance(value, str) and clean(value)
    ]


def _is_record(item: dict[str, Any]) -> bool:
    """An untitled record of short strings: `{country, amount}` fees, `{label, currency}`."""
    return (
        "title" not in item
        and "__component" not in item
        and len(_record_fields(item)) >= 2
        and not any(isinstance(item.get(key), str) for key in RICH_TEXT_KEYS - {"note"})
    )


def _is_card(item: dict[str, Any]) -> bool:
    if not isinstance(item.get("title"), str) or "__component" in item:
        return False
    nested = [
        value
        for key, value in item.items()
        if key not in IGNORED_KEYS and isinstance(value, (list, dict)) and not is_media(value)
    ]
    return not any(isinstance(value, list) and value for value in nested)


class CmsExtractor:
    def __init__(self, links: LinkCollector, widgets: WidgetSource | None = None) -> None:
        self.links = links
        self.widgets = widgets
        self.blocks: list[Block] = []
        self.empty_components: Counter[str] = Counter()
        self._owners: list[dict[str, Any]] = []
        self._seen_text: set[str] = set()
        self._last_heading: str | None = None
        self._text_events = 0  # text produced, counted before deduplication

    def extract(self, entry: dict[str, Any]) -> list[Block]:
        title = heading_of(entry)
        if title:
            self._heading(1, title)
        sections = entry.get("sections")
        if isinstance(sections, list):
            for section in sections:
                if isinstance(section, dict):
                    self._component(section, 2)
        content = entry.get("content")
        if isinstance(content, (dict, list)):  # articles: an optional lead, then the body
            body_start = len(self.blocks)
            self._value("content", content, 2)
            lead = entry.get("description")
            if isinstance(lead, str) and not self._lead_repeats_body(lead, body_start):
                for offset, block in enumerate(rich_text_blocks(lead, self.links)):
                    self.blocks.insert(body_start + offset, block)
        return self.blocks

    def _lead_repeats_body(self, lead: str, body_start: int) -> bool:
        """Article leads are usually the body's first sentence cut off with an ellipsis."""
        stem = clean(lead).rstrip(".… ")
        body = " ".join(
            block.text for block in self.blocks[body_start:] if isinstance(block, ParagraphBlock)
        )
        return bool(stem) and stem in body

    # -- structure -------------------------------------------------------------------

    def _component(self, node: dict[str, Any], level: int, census: bool = True) -> None:
        name = str(node.get("__component", ""))
        if name.startswith(SKIPPED_COMPONENT_PREFIXES) or name in SKIPPED_COMPONENTS:
            return
        self._owners.append(node)
        events, documents = self._text_events, len(self.links.documents)
        widget = False
        try:
            title = heading_of(node)
            if title:
                self._heading(level, title)
            inner = level + 1 if title else level
            rendered = self.widgets.render(name, inner) if self.widgets else None
            if isinstance(rendered, list):
                widget = True
                for block in rendered:
                    if isinstance(block, HeadingBlock):
                        self._heading(block.level, block.text)  # deduplicates repeats
                    else:
                        self._append(
                            block
                            if block.source
                            else block.model_copy(update={"source": self._source()})
                        )
            elif isinstance(rendered, dict):  # CMS-shaped runtime data (a landing page)
                widget = True
                self._runtime_entry(name, rendered, inner)
            self._fields(node, inner)
        finally:
            self._owners.pop()
        # Text that was deduplicated still counts: the component is not empty, its content
        # repeats another one's. So do documents recorded from file fields.
        produced = self._text_events > events or len(self.links.documents) > documents
        if census and not widget and not produced:
            self.empty_components[name] += 1

    def _runtime_entry(self, name: str, entry: dict[str, Any], level: int) -> None:
        """Walk runtime data shaped like a CMS entry: each section keeps its own heading."""
        for key, value in entry.items():
            if key in IGNORED_KEYS:
                continue
            if isinstance(value, dict) and not is_media(value):
                self._component({**value, "__component": f"{name}#{key}"}, level, census=False)
            else:
                self._value(key, value, level)

    def _fields(self, node: dict[str, Any], level: int) -> None:
        for key, value in node.items():
            if key in IGNORED_KEYS:
                continue
            if is_document_media(value):
                self._document(value, heading_of(node))
                continue
            self._value(key, value, level)

    def _document(self, media: dict[str, Any], title: str | None) -> None:
        """Record a document attached as a CMS file. Card titles such as "2026-cı il, III rüb
        üzrə" name only the period, so the nearest heading (the tab: "Maliyyə vəziyyəti") is
        prefixed."""
        name = title or clean(str(media.get("name") or "")) or None
        context = self._last_heading
        if name and context and context not in name:
            name = f"{context}: {name}"
        self.links.add(str(media["url"]), name)

    def _value(self, key: str, value: Any, level: int) -> None:
        if isinstance(value, str):
            if key in RICH_TEXT_KEYS:
                self._rich_text(value, level)
            elif key == "link":
                self.links.add(value, None)
        elif isinstance(value, dict):
            if is_media(value):
                return
            if key == "url":
                link = value.get("link")
                if isinstance(link, str):
                    self.links.add(link, None)
            elif key == "table":
                self._table(value)
            elif "__component" in value:
                self._component(value, level)
            else:
                self._fields(value, level)
        elif isinstance(value, list):
            self._collection(key, value, level)

    def _collection(self, key: str, items: list[Any], level: int) -> None:
        for item in items:
            if is_document_media(item):
                self._document(item, None)
        dicts = [item for item in items if isinstance(item, dict) and not is_media(item)]
        if not dicts:
            return
        if all(_is_term(item) for item in dicts):
            self._terms(dicts)
        elif all(_is_faq(item) for item in dicts):
            for item in dicts:
                self._faq(item)
        elif all(_is_tab(item) for item in dicts):
            for item in dicts:
                self._tab(item, level)
        elif all(_is_statistic(item) for item in dicts):
            terms = [Term(label=clean(item["value"]), value=clean(item["title"])) for item in dicts]
            self._append(TermsBlock(caption=None, items=terms, source=self._source()))
        elif all(_is_card(item) for item in dicts) and not any("__component" in i for i in dicts):
            self._cards(key, dicts)
        elif all(_is_record(item) for item in dicts):
            self._records(dicts)
        else:
            for item in dicts:
                if "__component" in item:
                    self._component(item, level)
                else:
                    title = heading_of(item)
                    if title:
                        self._heading(level, title)
                    self._fields(item, level + 1 if title else level)

    def _tab(self, item: dict[str, Any], level: int) -> None:
        titles = [heading_of(t) for t in item["trigger"] if isinstance(t, dict)]
        tab_title = " / ".join(title for title in titles if title)
        if tab_title:
            self._heading(level, tab_title)
        for content in item["content"]:
            if isinstance(content, dict) and not is_media(content):
                if "__component" in content:
                    self._component(content, level + 1)
                else:
                    self._fields(content, level + 1)

    # -- leaves ----------------------------------------------------------------------

    def _heading(self, level: int, text: str) -> None:
        if (
            self.blocks
            and isinstance(self.blocks[-1], HeadingBlock)
            and self.blocks[-1].text == text
        ):
            return
        self.blocks.append(HeadingBlock(level=min(level, 6), text=text, source=self._source()))
        self._last_heading = text

    def _rich_text(self, value: str, level: int) -> None:
        for block in rich_text_blocks(value, self.links, heading_offset=max(level - 2, 0)):
            self._append(block)

    def _terms(self, items: list[dict[str, Any]]) -> None:
        terms = []
        for item in items:
            label = clean(item["label"])
            value = markdown_text(item["term"], self.links, link_title=label)
            if label or value:
                terms.append(Term(label=label, value=value, cms_id=_int(item.get("id"))))
        if terms:
            self._append(TermsBlock(caption=self._last_heading, items=terms, source=self._source()))

    def _faq(self, item: dict[str, Any]) -> None:
        question = clean(item["trigger"])
        answer = blocks_to_text(rich_text_blocks(item["content"], self.links))
        if question and answer:
            self._append(
                FaqBlock(
                    question=question,
                    answer=answer,
                    source=self._source(cms_id=_int(item.get("id"))),
                )
            )

    def _records(self, items: list[dict[str, Any]]) -> None:
        """Untitled records become terms: the first field labels the rest ("Avropa ölkələri":
        "6 EUR-dan başlayaraq"; "Azərbaycan manatı": "AZN")."""
        terms = []
        for item in items:
            fields = _record_fields(item)
            terms.append(
                Term(label=fields[0], value="; ".join(fields[1:]), cms_id=_int(item.get("id")))
            )
        self._append(TermsBlock(caption=self._last_heading, items=terms, source=self._source()))

    def _card_documents(self, value: Any, context: str | None, depth: int = 0) -> None:
        """Documents anywhere inside a card: report tabs are cards holding `files.cards`."""
        if depth > 6:
            return
        if isinstance(value, dict):
            for item in value.values():
                if is_document_media(item):
                    title = heading_of(value)
                    name = (
                        f"{context}: {title}"
                        if context and title and context != title
                        else (title or context)
                    )
                    self.links.add(str(item["url"]), name)
                else:
                    self._card_documents(item, context, depth + 1)
        elif isinstance(value, list):
            for item in value:
                self._card_documents(item, context, depth + 1)

    def _cards(self, key: str, items: list[dict[str, Any]]) -> None:
        lines = []
        for item in items:
            title = clean(item["title"])
            for field, value in item.items():
                if is_document_media(value):  # report cards: {title, document}
                    self._document(value, title or None)
                elif field not in IGNORED_KEYS and isinstance(value, (dict, list)):
                    self._card_documents(value, title or self._last_heading)
            details = [
                blocks_to_text(rich_text_blocks(item[k], self.links))
                for k in ("subtitle", "description", "content", "body")
                if isinstance(item.get(k), str)
            ]
            detail = " ".join(d for d in details if d)
            lines.append(f"{title}: {detail}" if title and detail else title or detail)
        lines = [line for line in lines if line]
        if lines:
            owner = str(self._owners[-1].get("__component", "")) if self._owners else ""
            ordered = "stepper" in owner or key in {"steps"}
            self._append(ListBlock(ordered=ordered, items=lines, source=self._source()))

    def _table(self, value: dict[str, Any]) -> None:
        rows = value.get("rows") or value.get("body")
        if isinstance(rows, list) and rows and all(isinstance(r, list) for r in rows):
            cells = [[clean(str(c)) for c in row] for row in rows]
            self._append(TableBlock(rows=cells, header_rows=1, source=self._source()))

    def _append(self, block: Block) -> None:
        self._text_events += 1
        if isinstance(block, (ParagraphBlock, ListBlock, FaqBlock, TermsBlock)):
            key = json.dumps(
                block.model_dump(exclude={"source"}), ensure_ascii=False, sort_keys=True
            )
            if key in self._seen_text:  # carousels and repeated sections
                return
            self._seen_text.add(key)
        self.blocks.append(block)

    def _source(self, cms_id: int | None = None) -> SourceRef | None:
        if not self._owners:
            return None
        owner = self._owners[-1]
        return SourceRef(
            component=str(owner.get("__component", "")),
            cms_id=cms_id if cms_id is not None else _int(owner.get("id")),
        )


def blocks_to_text(blocks: list[Block]) -> str:
    """Flatten rich-text blocks into one string, for FAQ answers and card details."""
    parts: list[str] = []
    for block in blocks:
        match block:
            case HeadingBlock(text=text) | ParagraphBlock(text=text):
                parts.append(text)
            case ListBlock(items=items, ordered=ordered):
                parts.extend(
                    f"{index}. {item}" if ordered else f"- {item}"
                    for index, item in enumerate(items, 1)
                )
            case TableBlock(rows=rows):
                parts.extend(" | ".join(row) for row in rows)
            case _:
                pass
    return "\n".join(parts)


def breadcrumb(entry: dict[str, Any]) -> list[str]:
    """Ancestor titles from the CMS `parent` chain, root first (e.g. Fərdi > Kartlar)."""
    trail: list[str] = []
    for node in _ancestors(entry.get("parent")):
        title = heading_of(node)
        if title:
            trail.append(title)
    return list(reversed(trail))


def _ancestors(node: Any) -> Iterator[dict[str, Any]]:
    depth = 0
    while isinstance(node, dict) and depth < 12:
        yield node
        node = node.get("parent")
        depth += 1


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
