"""Choose which documents of the bank's report pages to extract.

The reports page attaches about 500 PDFs: every quarterly disclosure since 2016. The
documents page, investor relations, procurement reports and the standard-terms page keep
similar series (earnings per share, shareholder structure, complaint summaries, every past
version of the standard terms). Old editions add size and stale or superseded figures, so
by default only the latest edition of each report type is extracted ("Valyuta riski - 2026,
III rüb üzrə", not the 2016–2026 series). Documents without a period (tariffs, forms,
policies) are all kept.

A report type is a link title without its reporting period. Titles are typed by hand and
drift between quarters ("Currency risk - 2026, Q3", "Profit and loss: First quarter of
20256"), so two rules keep the choice sound:

- The CMS lists each tab newest first, so on one page the first title of a type is its
  latest edition, whatever the title says. Between pages, which repeat each other a
  quarter or a year apart, the later reporting period wins.
- An edition more than a year older than the newest document in its tab is a renamed or
  discontinued type, not a current report, and is left out.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from enum import StrEnum
from urllib.parse import urlparse

from abb_contracts.export import Page

ARCHIVE_PAGES = re.compile(
    r"^/(?:(?:en|ru)/)?(?:haqqimizda/hesabatlar|haqqimizda/senedler|investorlarla-elaqe"
    r"|haqqimizda/satinalmalar/satinalma-hesabatlari|standart-sertler-ve-melumatlandirma-formalari)"
    r"/?$"
)
_FULL_ARCHIVE = "hesabatlar"
_WINDOW = 3  # quarters: an edition up to a year behind its tab's newest is current

# Words that state the period, not the report, in az, en and ru titles.
_PERIOD_WORDS = frozenset(
    {
        *("rüb", "üzrə", "il", "cı", "ci", "cü", "cu", "ay", "illik"),
        *("q", "quarter", "of", "for", "the", "first", "second", "third", "fourth"),
        *("st", "nd", "rd", "th", "months", "month", "annual"),
        *("квартал", "кв", "года", "год", "г", "за", "на", "месяцев", "мес", "й"),
        *("первый", "второй", "третий", "четвертый", "четвёртый"),
        *("годовой", "годовые", "годовое"),
        *("i", "ii", "iii", "iv"),
    }
)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_DATE = re.compile(r"(?<!\d)\d{2}\.(\d{2})\.((?:19|20)\d{2})(?!\d)")
_QUARTER = re.compile(
    r"\bq([1-4])\b"
    r"|\b([1-4])(?:-?(?:st|nd|rd|th|й))?\s*(?:quarter|квартал|кв)"
    r"|\b(iv|i{1,3})\s*(?:rüb|квартал|кв)"
    r"|\b(first|second|third|fourth|первый|второй|третий|четвертый)\s+(?:quarter|квартал)"
)
_MONTHS = re.compile(r"\b(3|6|9|12)\s*(?:ay|months?|месяц\w*|мес)")
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
_ORDINAL = {
    "first": 1, "second": 2, "third": 3, "fourth": 4,
    "первый": 1, "второй": 2, "третий": 3, "четвертый": 4,
}  # fmt: skip


class ArchiveScope(StrEnum):
    LATEST = "latest"
    ALL = "all"
    NONE = "none"


def is_archive_page(url: str) -> bool:
    return bool(ARCHIVE_PAGES.match(urlparse(url).path))


def report_tab(title: str) -> str:
    """The tab a title was recorded under: "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə"."""
    tab, sep, _ = title.partition(": ")
    return tab if sep else ""


def report_kind(title: str) -> str:
    """The title without its period, as a bag of words, so word order and dates do not
    matter: "Valyuta riski - 2026, III rüb üzrə" and "Valyuta riski - 2025, IV rüb" match.
    A title that is only a period ("2026-cı il, III rüb üzrə") takes its tab's words."""
    tab, sep, rest = title.partition(": ")
    if not sep:
        tab, rest = "", title
    return " ".join(_words(rest) or _words(tab))


def reporting_period(title: str) -> int | None:
    """The quarter a title reports on, as year * 4 + quarter - 1; a bare year is its
    fourth quarter. None when the title names no year."""
    text = title.lower()
    if date := _DATE.search(text):
        return int(date[2]) * 4 + (int(date[1]) - 1) // 3
    years = [int(year) for year in _YEAR.findall(text)]
    if not years:
        return None
    quarter = 4
    if found := _QUARTER.search(text):
        number, roman, ordinal = found[1] or found[2], found[3], found[4]
        if number:
            quarter = int(number)
        elif roman:
            quarter = _ROMAN[roman]
        else:
            quarter = _ORDINAL[ordinal.replace("ё", "е")]
    elif months := _MONTHS.search(text):
        quarter = int(months[1]) // 3
    return max(years) * 4 + quarter - 1


def latest_editions(pages: Iterable[Page]) -> set[str]:
    """URLs of the latest edition of each report type, chosen per language."""
    archive = sorted(
        (page for page in pages if is_archive_page(page.url)),
        key=lambda page: (page.language, _FULL_ARCHIVE not in page.url, page.url),
    )
    chosen: set[str] = set()
    for language in {page.language for page in archive}:
        titled = [
            (page.url, document.url, document.title)
            for page in archive
            if page.language == language
            for document in page.linked_documents
            if document.title
        ]
        newest: dict[str, int] = defaultdict(lambda: -1)
        for _, _, title in titled:
            period = reporting_period(title)
            if period is not None:
                newest[report_tab(title)] = max(newest[report_tab(title)], period)
        best: dict[str, tuple[int | None, str, str]] = {}
        seen: set[tuple[str, str]] = set()
        for page_url, url, title in titled:
            kind = report_kind(title)
            if (page_url, kind) in seen:
                continue  # an older edition on the same page
            seen.add((page_url, kind))
            period = reporting_period(title)
            held = best.get(kind)
            if held is None or (period is not None and held[0] is not None and period > held[0]):
                best[kind] = (period, url, title)
        for period, url, title in best.values():
            if period is None or period >= newest[report_tab(title)] - _WINDOW:
                chosen.add(url)
    return chosen


def _words(text: str) -> list[str]:
    return sorted(w for w in re.findall(r"[^\W\d_]+", text.lower()) if w not in _PERIOD_WORDS)
