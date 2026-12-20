import json

from abb_scraper.flight import extract_flight, find_page_entry, iter_rows, parse_rows


def _html(*chunks: str) -> str:
    scripts = "".join(
        f"<script>self.__next_f.push({json.dumps([1, chunk], ensure_ascii=False)})</script>"
        for chunk in chunks
    )
    return f"<html><body><script>self.__next_f.push([0])</script>{scripts}</body></html>"


def _text_row(row_id: str, text: str) -> str:
    return f"{row_id}:T{len(text.encode()):x},{text}"


def test_text_rows_are_measured_in_utf8_bytes() -> None:
    body = "<p>Komissiya: 2,5% — minimum 2 ₼; ödəniş üçün əlavə şərt.</p>"
    flight = extract_flight(_html('1:["$","div"]\n', _text_row("2", body), '3:{"ok":true}\n'))

    rows = dict(iter_rows(flight))

    assert rows["2"] == body
    assert rows["3"] == {"ok": True}


def test_tagged_and_malformed_rows_are_skipped() -> None:
    flight = extract_flight(_html('4:I["chunk.js"]\n5:HL["/font.woff2"]\n6:{broken\n7:[1,2]\n'))
    assert dict(iter_rows(flight)) == {"7": [1, 2]}


def test_page_entry_matches_slug_and_resolves_references() -> None:
    menu = {"slug": "kartlar", "sections": [{"__component": "x.menu", "title": "Menu"}]}
    page = {
        "slug": "tamkart",
        "title": "TamKart",
        "sections": [{"__component": "x.text", "body": "$a"}],
    }
    payload = f"1:{json.dumps(menu)}\n" + f"2:{json.dumps(page)}\n" + _text_row("a", "<p>Mətn</p>")
    rows = parse_rows(extract_flight(_html(payload)))

    entry = find_page_entry(rows, "/ferdi/kartlar/tamkart")

    assert entry is not None
    assert entry["title"] == "TamKart"
    assert entry["sections"][0]["body"] == "<p>Mətn</p>"


def test_escaped_dollar_and_unknown_markers_are_left_alone() -> None:
    page = {"slug": "p", "sections": [{"price": "$$5", "lazy": "$L1f", "missing": "$ff"}]}
    rows = parse_rows(extract_flight(_html(f"1:{json.dumps(page)}\n")))
    entry = find_page_entry(rows, "/p")
    assert entry is not None
    assert entry["sections"][0] == {"price": "$5", "lazy": "$L1f", "missing": "$ff"}


def test_entry_url_beats_a_mistyped_slug() -> None:
    """The English business-loans page: slug `biznes-kreditler`, URL `.../biznes-kreditleri`."""
    parent = {
        "slug": "kicik-ve-orta-biznes",
        "url": "biznes/kicik-ve-orta-biznes",
        "sections": [{}],
    }
    page = {
        "slug": "biznes-kreditler",
        "url": "biznes/kicik-ve-orta-biznes/biznes-kreditleri",
        "title": "Business loans",
        "sections": [{"__component": "x.text", "body": "Loans"}],
    }
    rows = parse_rows(extract_flight(_html(f"1:{json.dumps(parent)}\n2:{json.dumps(page)}\n")))

    entry = find_page_entry(rows, "/en/biznes/kicik-ve-orta-biznes/biznes-kreditleri")

    assert entry is not None
    assert entry["title"] == "Business loans"
