"""Turn CMS rich text (HTML fragments and markdown-style links) into export blocks.

CMS fields mix three formats: HTML pasted from Word (`<p class="MsoNormal">`), HTML lists
and tables, and plain strings with markdown links such as `[**Yükləyin**](https://…pdf)`.
Text is normalised (non-breaking spaces, runs of whitespace) but never reworded: passages
must quote the page.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString, PreformattedString

from abb_contracts.export import (
    Block,
    HeadingBlock,
    LinkedDocument,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)

DOCUMENT_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx")
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")
_MARKDOWN_EMPHASIS = re.compile(r"(\*\*|__)(.+?)\1")
_SPACES = re.compile(r"[ \t\r\f\v\u00a0\u2009\u200b]+")
_BLOCK_TAGS = {"p", "div", "section", "article", "ul", "ol", "table", "blockquote", "figure"}
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_LINES = [*sorted(_BLOCK_TAGS), *_HEADINGS, "li", "tr"]
_SKIP_TAGS = {"script", "style", "noscript", "svg", "img", "iframe", "button", "form", "input"}


def clean(text: str) -> str:
    """Collapse spaces within lines, drop blank lines, keep meaningful line breaks."""
    lines = (_SPACES.sub(" ", line).strip() for line in text.replace("\r\n", "\n").split("\n"))
    return "\n".join(line for line in lines if line)


def is_document_url(url: str) -> bool:
    return urlparse(url).path.lower().endswith(DOCUMENT_EXTENSIONS)


@dataclass
class LinkCollector:
    """Documents linked from a page, in first-seen order, deduplicated by URL."""

    base_url: str
    documents: dict[str, LinkedDocument] = field(default_factory=dict)

    def add(self, href: str, title: str | None) -> None:
        url = _without_tracking(urljoin(self.base_url, href.strip()))
        if not is_document_url(url) or url in self.documents:
            return
        self.documents[url] = LinkedDocument(url=url, title=clean(title or "") or None)


def _without_tracking(url: str) -> str:
    """Drop analytics parameters (`_gl`, `utm_*`, `gclid`) that make one file look like many."""
    parts = urlparse(url)
    if not parts.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.startswith(("utm_", "_gl", "_ga", "gclid", "fbclid"))
    ]
    return parts._replace(query=urlencode(kept)).geturl()


def markdown_text(value: str, links: LinkCollector, link_title: str | None = None) -> str:
    """Plain text from a string with markdown links and emphasis; document links are kept."""

    def replace(match: re.Match[str]) -> str:
        text = _MARKDOWN_EMPHASIS.sub(r"\2", match.group(1))
        links.add(match.group(2), link_title or text)
        return text

    return clean(_MARKDOWN_EMPHASIS.sub(r"\2", _MARKDOWN_LINK.sub(replace, value)))


def looks_like_html(value: str) -> bool:
    return bool(re.search(r"<(p|div|ul|ol|li|br|table|h[1-6]|span|a|strong|b|em)\b", value, re.I))


def rich_text_blocks(value: str, links: LinkCollector, heading_offset: int = 0) -> list[Block]:
    """Blocks from a CMS rich-text field, whether it holds HTML or plain/markdown text."""
    if looks_like_html(value):
        return html_blocks(value, links, heading_offset)
    text = markdown_text(value, links)
    return [ParagraphBlock(text=text)] if text else []


def html_blocks(markup: str, links: LinkCollector, heading_offset: int = 0) -> list[Block]:
    soup = BeautifulSoup(markup, "lxml")
    root = soup.body or soup
    blocks: list[Block] = []
    _walk(root, blocks, links, heading_offset)
    return blocks


def _walk(node: Tag, blocks: list[Block], links: LinkCollector, heading_offset: int) -> None:
    inline: list[str] = []

    def flush() -> None:
        text = clean("".join(inline))
        if text:
            blocks.append(ParagraphBlock(text=text))
        inline.clear()

    for child in node.children:
        if isinstance(child, PreformattedString):  # comments, CDATA, doctype: never page text
            continue
        if isinstance(child, NavigableString):
            inline.append(str(child))
            continue
        if not isinstance(child, Tag) or child.name in _SKIP_TAGS:
            continue
        name = child.name.lower()
        if name in _HEADINGS:
            flush()
            text = _inline_text(child, links)
            if text:
                level = min(_HEADINGS[name] + heading_offset, 6)
                blocks.append(HeadingBlock(level=level, text=text))
        elif name in {"ul", "ol"}:
            flush()
            items = [_inline_text(li, links) for li in child.find_all("li", recursive=False)]
            items = [item for item in items if item]
            if items:
                blocks.append(ListBlock(ordered=name == "ol", items=items))
        elif name == "table":
            flush()
            table = _table(child, links)
            if table:
                blocks.append(table)
        elif name in _BLOCK_TAGS:
            flush()
            if any(isinstance(c, Tag) and c.name in _BLOCK_TAGS | set(_HEADINGS) for c in child):
                _walk(child, blocks, links, heading_offset)
            else:
                text = _inline_text(child, links)
                if text:
                    blocks.append(ParagraphBlock(text=text))
        elif name == "br":
            inline.append("\n")
        else:
            inline.append(_inline_text(child, links, keep_edges=True))
    flush()


def _inline_text(node: Tag, links: LinkCollector, keep_edges: bool = False) -> str:
    for anchor in node.find_all("a", href=True):
        links.add(str(anchor["href"]), anchor.get_text(" ", strip=True))
    for line_break in node.find_all("br"):
        line_break.replace_with("\n")
    for block in node.find_all(_LINES):  # "<p>10 AZN</p><p>min 2 AZN</p>" is two lines
        block.insert_before("\n")
        block.insert_after("\n")
    text = node.get_text("")
    if keep_edges:
        return _SPACES.sub(" ", text)
    return clean(text)


def _table(node: Tag, links: LinkCollector) -> TableBlock | None:
    """A rectangular grid: `colspan` and `rowspan` cells are repeated into every slot they cover.

    Without the expansion a merged header or row label shifts values into the wrong column,
    and a fee can no longer be traced to its row, column, and qualifier. ABB marks header
    rows with `<td>` rather than `<th>`, so without `<th>`/`<thead>` the first row is taken
    as the header; repeating it as context is harmless even when it is not one.
    """
    grid: list[list[str]] = []
    spans_from_above: dict[int, tuple[str, int]] = {}  # column -> (text, rows still covered)
    header_rows = 0
    for tr in node.find_all("tr"):
        row: list[str] = []

        def fill_spans(row: list[str] = row) -> None:
            while len(row) in spans_from_above:
                column = len(row)
                text, remaining = spans_from_above[column]
                row.append(text)
                if remaining <= 1:
                    del spans_from_above[column]
                else:
                    spans_from_above[column] = (text, remaining - 1)

        cells = tr.find_all(["th", "td"], recursive=False)
        for cell in cells:
            fill_spans()
            text = _inline_text(cell, links)
            colspan, rowspan = _span(cell.get("colspan"), 20), _span(cell.get("rowspan"), 50)
            for _ in range(colspan):
                if rowspan > 1:
                    spans_from_above[len(row)] = (text, rowspan - 1)
                row.append(text)
        fill_spans()
        if not any(row):
            continue
        is_header = tr.find_parent("thead") is not None or (
            bool(cells) and all(cell.name == "th" for cell in cells)
        )
        if is_header and header_rows == len(grid):
            header_rows += 1
        grid.append(row)

    if not grid:
        return None
    width = max(len(row) for row in grid)
    rows = [row + [""] * (width - len(row)) for row in grid]
    if header_rows == 0 and len(rows) >= 2:
        header_rows = 1
    caption_tag = node.find("caption")
    caption = _inline_text(caption_tag, links) if caption_tag else None
    return TableBlock(caption=caption or None, rows=rows, header_rows=header_rows)


def _span(value: object, limit: int) -> int:
    try:
        return max(1, min(int(str(value)), limit))
    except (TypeError, ValueError):
        return 1
