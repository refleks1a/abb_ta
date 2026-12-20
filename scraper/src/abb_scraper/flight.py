"""Decode the React Server Components ("flight") payload that Next.js embeds in each page.

abb-bank.az renders product tariffs and FAQ answers only from this payload, so the
scraper reads the CMS data here instead of the rendered HTML.

The payload arrives as `self.__next_f.push([1, "<chunk>"])` script tags. Joined, the
chunks form rows of `<hex id>:<value>` separated by newlines, where a value is either JSON,
a tagged row (`I[...]`, `HL[...]`, `E{...}`) we do not need, or `T<hex length>,<text>`, a text
chunk whose length is counted in UTF-8 bytes and which is not newline-terminated. Long CMS
strings, such as article bodies, are moved into their own row and referenced as `"$<hex id>"`.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

_PUSH = re.compile(r"self\.__next_f\.push\((\[.*?\])\)\s*;?\s*</script>", re.DOTALL)
_REFERENCE = re.compile(r"\$([0-9a-f]+)")
_MAX_DEPTH = 64
LOCALE_PREFIXES = frozenset({"en", "ru"})


def extract_flight(html: str) -> bytes:
    """Join the data chunks of the page's flight payload. Empty when the page has none."""
    chunks: list[str] = []
    for match in _PUSH.finditer(html):
        try:
            item = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(item, list) and len(item) == 2 and item[0] == 1 and isinstance(item[1], str):
            chunks.append(item[1])
    return "".join(chunks).encode()


def iter_rows(flight: bytes) -> Iterator[tuple[str, Any]]:
    """Yield `(row id, value)` for JSON and text rows. Malformed rows are skipped."""
    position, size = 0, len(flight)
    while position < size:
        colon = flight.find(b":", position)
        if colon < 0:
            return
        row_id = flight[position:colon].decode("ascii", "replace").strip()
        position = colon + 1

        if flight[position : position + 1] == b"T":
            comma = flight.find(b",", position)
            try:
                length = int(flight[position + 1 : comma], 16)
            except ValueError:
                return
            start = comma + 1
            yield row_id, flight[start : start + length].decode("utf-8", "replace")
            position = start + length
            continue

        end = flight.find(b"\n", position)
        end = size if end < 0 else end
        line, position = flight[position:end], end + 1
        if not line or line[:1].isupper():  # tagged rows: module imports, hints, errors
            continue
        try:
            yield row_id, json.loads(line)
        except json.JSONDecodeError:
            continue


def walk(value: Any) -> Iterator[dict[str, Any]]:
    """Every dict nested anywhere in a decoded value, depth first."""
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            yield current
            stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            stack.extend(reversed(current))


def parse_rows(flight: bytes) -> dict[str, Any]:
    """All JSON and text rows by id. A later row with the same id replaces an earlier one."""
    return dict(iter_rows(flight))


def resolve(value: Any, rows: dict[str, Any], depth: int = 0) -> Any:
    """Replace `"$<hex>"` row references with the rows they name; `"$$"` escapes a dollar.

    Other `$`-prefixed markers (lazy components, promises, `$undefined`) are left as they are:
    they never carry CMS text.
    """
    if depth > _MAX_DEPTH:
        return value
    if isinstance(value, str) and value.startswith("$"):
        if value.startswith("$$"):
            return value[1:]
        reference = _REFERENCE.fullmatch(value)
        if reference and reference.group(1) in rows:
            return resolve(rows[reference.group(1)], rows, depth + 1)
        return value
    if isinstance(value, list):
        return [resolve(item, rows, depth + 1) for item in value]
    if isinstance(value, dict):
        return {key: resolve(item, rows, depth + 1) for key, item in value.items()}
    return value


def find_page_entry(rows: dict[str, Any], path: str) -> dict[str, Any] | None:
    """The CMS entry for this page, with row references resolved.

    Product and help pages keep their components in `sections`; articles keep them in
    `content`. The payload also carries menu and layout entries with components of their
    own, so the entry must belong to this page: its `url` equals the path (language prefix
    removed) or, failing that, its `slug` equals the last path segment. `url` wins because
    slugs carry editor typos (`biznes-kreditler` at `.../biznes-kreditleri`). Among equal
    matches, the largest entry wins. An entry with empty `sections` is still returned: the
    CMS page exists but has no content.
    """
    parts = [part for part in path.strip("/").split("/") if part]
    if parts and parts[0] in LOCALE_PREFIXES:
        parts = parts[1:]
    page_path, slug = "/".join(parts), (parts[-1] if parts else "")
    best: tuple[int, int, dict[str, Any]] | None = None
    for value in rows.values():
        for entry in walk(value):
            has_body = isinstance(entry.get("sections"), list) or isinstance(
                entry.get("content"), (dict, list)
            )
            if not has_body:
                continue
            url = str(entry.get("url") or "").strip("/")
            rank = 2 if url and url == page_path else 1 if entry.get("slug") == slug else 0
            if not rank:
                continue
            size = len(json.dumps(entry, ensure_ascii=False))
            if best is None or (rank, size) > best[:2]:
                best = (rank, size, entry)
    if best is None:
        return None
    resolved: dict[str, Any] = resolve(best[2], rows)
    return resolved
