"""Map runtime branch, ATM, and terminal records to exported service points.

Two source shapes exist. CMS records (branches, departments, offices abroad) carry
`title`, `address`, `coordinates {lat, lng}`, `work_time`, `phone_numbers`, `emails`, and
`subways`; they are translated per language and share a `documentId` across languages.
Gateway records (ATMs, payment terminals) carry `name`, `address`, `location {lat, lon}`,
and flags such as `atmCashIn`, `fullDay`, and `workOnWeekend`; names are the bank's internal
machine names and addresses are mostly untranslated.

Kept verbatim: names, addresses, hours, phone numbers, metro stations. Dropped on purpose:
branch directors' names (a person's name adds nothing to "where is the nearest branch"),
images, and CMS bookkeeping. Phone fields holding placeholders (", ") or coordinates are
dropped as data errors.
"""

import re
from typing import Any
from urllib.parse import urljoin

from abb_contracts.export import ServicePoint, ServicePointKind
from abb_scraper.runtime import RuntimeData
from abb_scraper.text import clean

LANGUAGE_PREFIX = {"az": "/", "en": "/en/", "ru": "/ru/"}
_PHONE = re.compile(r"^[\d\s()+\-]+$")
_COORDINATES = re.compile(r"^-?\d{1,3}\.\d+\s*,\s*-?\d{1,3}\.\d+$")

# Feature labels for gateway flags. "Cash-in" is the site's own term in every language.
_CASH_IN = "Cash-in"
_ALL_DAY = "24/7"
_WEEKENDS = {"az": "Həftəsonu işləyir", "en": "Open on weekends", "ru": "Работает в выходные"}


def service_points(runtime: RuntimeData, base_url: str, languages: list[str]) -> list[ServicePoint]:
    points: list[ServicePoint] = []
    for language in languages:
        features = runtime.get("branch_features", language) or {}
        for name, kind, page in (
            ("branches", ServicePointKind.BRANCH, "filiallar"),
            ("departments", ServicePointKind.DEPARTMENT, "shobeler"),
            ("abroad_offices", ServicePointKind.ABROAD_OFFICE, "xaricde"),
        ):
            for record in _records(runtime.get(name, language)):
                point = _cms_point(record, kind, language, _page(base_url, language, page))
                if point is not None:
                    extra = features.get(record.get("documentId"), []) if features else []
                    points.append(point.model_copy(update={"features": list(extra)}))
        for name, kind, page in (
            ("atms", ServicePointKind.ATM, "atm"),
            ("payment_terminals", ServicePointKind.PAYMENT_TERMINAL, "terminallar"),
        ):
            seen: set[str] = set()
            for record in _records(runtime.get(name, language)):
                point = _gateway_point(record, kind, language, _page(base_url, language, page))
                if point is not None and point.id not in seen:  # a few machines are listed twice
                    seen.add(point.id)
                    points.append(point)
    return points


def _cms_point(
    record: dict[str, Any], kind: ServicePointKind, language: str, source_url: str
) -> ServicePoint | None:
    name = _text(record.get("title"))
    document_id = record.get("documentId") or record.get("id")
    if not name or document_id is None:
        return None
    coordinates = record.get("coordinates") or {}
    return ServicePoint(
        id=f"{kind.value}:{document_id}",
        kind=kind,
        language=language,
        name=name,
        address=_text(record.get("address")),
        latitude=_float(coordinates.get("lat")),
        longitude=_float(coordinates.get("lng")),
        opening_hours=_texts(record.get("work_time")),
        phones=[p for p in _texts(record.get("phone_numbers")) if _is_phone(p)],
        emails=_texts(record.get("emails")),
        metro_stations=[_metro(s) for s in _records(record.get("subways")) if s.get("name")],
        branch_code=record.get("branch_code")
        if isinstance(record.get("branch_code"), int)
        else None,
        source_url=source_url,
    )


def _gateway_point(
    record: dict[str, Any], kind: ServicePointKind, language: str, source_url: str
) -> ServicePoint | None:
    name = _text(record.get("name"))
    machine_id = record.get("extId") or record.get("cmsId")
    if not name or machine_id is None:
        return None
    location = record.get("location") or {}
    features = []
    if record.get("atmCashIn") is True:
        features.append(_CASH_IN)
    if record.get("fullDay") is True:
        features.append(_ALL_DAY)
    if record.get("workOnWeekend") is True:
        features.append(_WEEKENDS.get(language, _WEEKENDS["en"]))
    hours = _text(record.get("workingTime"))
    phone = _text(record.get("phone"))
    return ServicePoint(
        id=f"{kind.value}:{machine_id}",
        kind=kind,
        language=language,
        name=name,
        address=_text(record.get("address")),
        latitude=_float(location.get("lat")),
        longitude=_float(location.get("lon")),
        opening_hours=[hours] if hours else [],
        phones=[phone] if phone and _is_phone(phone) else [],
        features=features,
        source_url=source_url,
    )


def _metro(station: dict[str, Any]) -> str:
    name = clean(str(station["name"]))
    time = _text(station.get("time"))
    return f"{name} ({time})" if time else name


def _is_phone(value: str) -> bool:
    """ "(+994 12) 493 00 91" and the short number "937" are phones; ", " and "40.1,48.1"
    (coordinates typed into the phone field) are not."""
    digits = sum(ch.isdigit() for ch in value)
    return digits >= 3 and bool(_PHONE.match(value)) and not _COORDINATES.match(value)


def _page(base_url: str, language: str, page: str) -> str:
    return urljoin(base_url, LANGUAGE_PREFIX.get(language, "/") + page)


def _records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _texts(value: Any) -> list[str]:
    """Text of `[{"text": ...}]` lists (hours, phones, emails)."""
    texts = (_text(item.get("text")) for item in _records(value))
    return [text for text in texts if text]


def _text(value: Any) -> str | None:
    return (clean(value) or None) if isinstance(value, str) else None


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
