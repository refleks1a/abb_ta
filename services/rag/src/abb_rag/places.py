"""Branches, ATMs and payment terminals near a place, from the bank's own list.

A named area ("Xırdalan", "28 May metrosu") is found in the points' own addresses, names and
metro stations; its position is the middle of the points there. No outside map or geocoder
is asked, so neither the area nor the user's position leaves the service.
"""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from statistics import median
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from abb_rag.guardrails import Language
from abb_rag.hours import hours_shown
from abb_rag.lexical import lower
from abb_rag.models import Page, Passage, ServicePoint

EARTH_RADIUS_M = 6_371_000
CLUSTER_M = 12_000  # points farther apart than this are not one area
METRO_MINUTES = 25  # about 2 km; a station farther away says little about where a point is
SAME_SPOT_M = 15
SAME_ADDRESS_M = 100
FEW = 3  # fewer mentions of a settlement than this give way to a station of the same name


class Feature(StrEnum):
    CASH_IN = "cash_in"
    WEEKENDS = "weekends"
    ALL_DAY = "24_7"
    SAFE_BOX = "safe_box"


# The site's own filter labels, which only the Azerbaijani copy carries in full.
FEATURE_LABELS = {
    "Cash-in": Feature.CASH_IN,
    "Həftəsonu işləyir": Feature.WEEKENDS,
    "Həftəsonu işləyən filiallar": Feature.WEEKENDS,
    "24/7": Feature.ALL_DAY,
    "Seyf olan filiallar": Feature.SAFE_BOX,
}


# Saturday or Sunday with hours; "Bazar ertəsi" is Monday. Six ASAN branches open on Saturday
# lack the weekend label.
_WEEKEND_HOURS = re.compile(r"(?:Şənbə|Bazar(?! ertəsi)).*\d{1,2}[:.]\d{2}")


@dataclass(frozen=True)
class Position:
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Point:
    """A service point as filtered and placed: features from the Azerbaijani copy, and the
    name, address and stations of every language, folded for matching."""

    point_id: str
    kind: str
    position: Position
    features: frozenset[Feature]
    names: tuple[tuple[str, ...], ...] = ()
    addresses: tuple[tuple[str, ...], ...] = ()
    stations: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Area:
    """A named area: its middle, the points that mention it, and those named after it.
    `is_place` tells a district, town or settlement, which has an inside, from a station,
    street or landmark."""

    center: Position
    members: frozenset[str]
    is_place: bool = False
    named: frozenset[str] = field(default_factory=frozenset)


def distance_m(a: Position, b: Position) -> float:
    """Great-circle distance in metres."""
    lat_a, lat_b = math.radians(a.latitude), math.radians(b.latitude)
    d_lat = lat_b - lat_a
    d_lon = math.radians(b.longitude - a.longitude)
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat_a) * math.cos(lat_b) * math.sin(d_lon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


_FOLD = str.maketrans("əıöüşçğё", "eiouscg" + "е")
_WORD = re.compile(r"[^\W_]+")
_STATION = re.compile(r"^(.*?)\s*\((\d+)\s*dəq")


def words(text: str) -> tuple[str, ...]:
    """Lower-case words without the marks people often leave out: "Xırdalan" and "xirdalan"
    are the same."""
    return tuple(_WORD.findall(lower(text).translate(_FOLD)))


def near_stations(stations: Iterable[str]) -> list[str]:
    """Station names within a short walk: "Sahil (8 dəqiqə)" gives "Sahil"."""
    names = []
    for station in stations:
        match = _STATION.match(station)
        if match is None:
            names.append(station)
        elif int(match.group(2)) <= METRO_MINUTES:
            names.append(match.group(1))
    return names


_PLACE = frozenset(
    "rayonu rayon ray r rn seheri seher seh s qesebesi qesebe qes q kendi kend district city "
    "settlement village район р город г поселок пос".split()
)
_METRO = frozenset("metro metrosu metrostansiyasi m stansiyasi station метро станция".split())
_STREET = frozenset(
    "kucesi kuc kuce k prospekti prospekt pr pros sosesi sos meydani donge dongesi street str "
    "avenue ave".split()
)
# Russian puts these words before the name.
_STREET_BEFORE = frozenset({"улица", "ул", "проспект", "пр", "шоссе", "ш"})
_PLACE_BEFORE = frozenset({"город", "г", "поселок", "пос"})
_FILLER = frozenset({"abb", "nu", "yaxinliginda", "yaxininda", "near", "the", "in", "возле"})
_CAPITAL = {"baki", "baku", "баку"}
_ENDINGS = re.compile(r"(?:n?[iu]n?|n?d[ae]n?|y?l[ae]|y?[ae]|s[iu]|d[iu]r)")


def _same(word: str, wanted: str) -> bool:
    """The word itself, or it with one Azerbaijani ending on either side."""
    if word == wanted:
        return True
    long, short = (word, wanted) if len(word) > len(wanted) else (wanted, word)
    return (
        len(short) >= 4
        and long.startswith(short)
        and _ENDINGS.fullmatch(long[len(short) :]) is not None
    )


def _is_initial(word: str) -> bool:
    """A person's initial, as in "N.Nərimanov pr."; "r" and "s" shorten "rayon" and "şəhər"."""
    return len(word) == 1 and word.isalpha() and word not in "rs"


def _find(text: Sequence[str], wanted: Sequence[str]) -> list[int]:
    size = len(wanted)
    return [
        start
        for start in range(len(text) - size + 1)
        if all(_same(text[start + i], wanted[i]) for i in range(size))
    ]


class _Match(StrEnum):
    PLACE = "place"  # "Nizami rayonu", or the address begins with it
    METRO = "metro"
    STREET = "street"  # "Nizami küçəsi", "N.Nərimanov pr."
    OTHER = "other"


def _kinds(point: Point, wanted: Sequence[str]) -> set[_Match]:
    kinds = set()
    if any(_find(station, wanted) for station in point.stations):
        kinds.add(_Match.METRO)
    for address in point.addresses:
        for start in _find(address, wanted):
            before = address[start - 1] if start else ""
            after = address[start + len(wanted)] if start + len(wanted) < len(address) else ""
            if after in _METRO and before not in _METRO:
                kinds.add(_Match.METRO)
            elif before in _PLACE_BEFORE:
                kinds.add(_Match.PLACE)
            elif after in _STREET or before in _STREET_BEFORE or _is_initial(before):
                kinds.add(_Match.STREET)
            elif after in _PLACE or start == 0:
                kinds.add(_Match.PLACE)
            else:
                kinds.add(_Match.OTHER)
    if any(_find(name, wanted) for name in point.names):
        kinds.add(_Match.OTHER)
    return kinds


def find_area(name: str, points: Sequence[Point]) -> Area | None:
    """The area a person names, or None when no address, name or station mentions it.

    One name can be a district, a station and a street in ten towns. What the person says
    decides ("metrosu", "küçəsi"); otherwise a district, town or settlement comes first,
    then a station, then any other mention, and a street last. Mentions far from the rest,
    such as the same street in another town, are left out."""
    said = words(name)
    generic = _PLACE | _METRO | _STREET | _FILLER | _STREET_BEFORE | _PLACE_BEFORE
    wanted = [word for word in said if word not in generic]
    if len(wanted) > 1:
        wanted = [word for word in wanted if word not in _CAPITAL] or wanted
    if not wanted:
        return None
    found = {point.point_id: _kinds(point, wanted) for point in points}

    def matching(kind: _Match) -> list[Point]:
        return [point for point in points if kind in found[point.point_id]]

    order = [_Match.PLACE, _Match.METRO, _Match.OTHER, _Match.STREET]
    if _METRO & set(said):  # a station the bank does not mention is not known: ask instead
        order = [_Match.METRO]
    elif (_STREET | _STREET_BEFORE) & set(said):
        order = [_Match.STREET, _Match.OTHER]
    elif matching(_Match.METRO) and len(matching(_Match.PLACE)) < FEW:
        order = [_Match.METRO]
    kind = next((kind for kind in order if matching(kind)), None)
    if kind is None:
        return None
    members = _densest(matching(kind))
    center = Position(
        median(point.position.latitude for point in members),
        median(point.position.longitude for point in members),
    )
    named = frozenset(
        point.point_id for point in points if any(_find(text, wanted) for text in point.names)
    )
    return Area(center, frozenset(point.point_id for point in members), kind is _Match.PLACE, named)


def _densest(points: list[Point]) -> list[Point]:
    """The largest group of points around one of them."""
    groups = (
        [other for other in points if distance_m(point.position, other.position) <= CLUSTER_M]
        for point in points
    )
    return max(groups, key=len)


@dataclass(frozen=True)
class Found:
    """Points standing at one spot, as one result: a branch lobby may hold three ATMs."""

    points: tuple[Point, ...]
    distance: float

    @property
    def features(self) -> list[Feature]:
        """What every point here offers, in a fixed order."""
        shared = frozenset.intersection(*(point.features for point in self.points))
        return [feature for feature in Feature if feature in shared]


def offers(point: Point, wanted: Iterable[Feature]) -> bool:
    """Whether the point has every feature. One open all day is open on weekends too."""
    return all(
        feature in point.features
        or (feature is Feature.WEEKENDS and Feature.ALL_DAY in point.features)
        for feature in wanted
    )


def nearest_points(
    points: Iterable[Point], origin: Position, limit: int, area: Area | None = None
) -> list[Found]:
    """The `limit` closest spots to `origin`. For an `area`, a branch named after it comes
    first, then the points inside it, then the others."""

    def rank(point: Point) -> tuple[bool, bool, float]:
        named = area is not None and point.kind != "atm" and point.point_id in area.named
        inside = area is None or not area.is_place or point.point_id in area.members
        return not named, not inside, distance_m(origin, point.position)

    spots: list[list[Point]] = []
    for point in sorted(points, key=rank):
        spot = next((group for group in spots if _same_spot(group[0], point)), None)
        if spot is not None:
            spot.append(point)
        elif len(spots) < limit:
            spots.append([point])
    return [Found(tuple(group), distance_m(origin, group[0].position)) for group in spots]


def _same_spot(a: Point, b: Point) -> bool:
    """Whether two points stand together: the same kind within 15 m, or 100 m at one address."""
    apart = distance_m(a.position, b.position)
    return a.kind == b.kind and (
        apart <= SAME_SPOT_M or (apart <= SAME_ADDRESS_M and a.addresses[:1] == b.addresses[:1])
    )


# A ready snapshot never changes, so its points are read and folded once.
_LOADED: dict[UUID, list[Point]] = {}
MAX_LOADED = 4


async def snapshot_points(session: AsyncSession, dataset_id: UUID) -> list[Point]:
    """The points of a ready snapshot, kept in memory for the last few snapshots used."""
    if dataset_id not in _LOADED:
        points = await load_points(session, dataset_id)
        while len(_LOADED) >= MAX_LOADED:
            _LOADED.pop(next(iter(_LOADED)))
        _LOADED[dataset_id] = points
    return _LOADED[dataset_id]


async def load_points(session: AsyncSession, dataset_id: UUID) -> list[Point]:
    """Every branch, department, ATM and payment terminal of the snapshot, its language
    copies joined. Offices abroad are left out: nobody asks for the nearest one."""
    rows = await session.execute(
        select(
            ServicePoint.point_id,
            ServicePoint.kind,
            ServicePoint.language,
            ServicePoint.name,
            ServicePoint.address,
            ServicePoint.latitude,
            ServicePoint.longitude,
            ServicePoint.features,
            ServicePoint.metro_stations,
            ServicePoint.opening_hours,
        ).where(
            ServicePoint.dataset_id == dataset_id,
            ServicePoint.kind != "abroad_office",
            ServicePoint.latitude.is_not(None),
            ServicePoint.longitude.is_not(None),
        )
    )
    copies: dict[str, list[Any]] = {}
    for row in rows:
        copies.setdefault(row.point_id, []).append(row)
    return [_joined(point_id, group) for point_id, group in copies.items()]


def _joined(point_id: str, copies: list[Any]) -> Point:
    main = next((copy for copy in copies if copy.language == "az"), copies[0])
    return Point(
        point_id=point_id,
        kind=main.kind,
        position=Position(main.latitude, main.longitude),
        features=frozenset(
            [
                FEATURE_LABELS[label]
                for copy in copies
                for label in copy.features
                if label in FEATURE_LABELS
            ]
            + [Feature.WEEKENDS for line in main.opening_hours if _WEEKEND_HOURS.search(line)]
        ),
        names=tuple(words(copy.name) for copy in copies),
        addresses=tuple(words(copy.address or "") for copy in copies),
        stations=tuple(
            words(name) for copy in copies for name in near_stations(copy.metro_stations)
        ),
    )


@dataclass(frozen=True)
class Entry:
    """A point as shown in one language, with the saved passage its hours come from."""

    point: ServicePoint
    passage: Passage
    page: Page
    hours: list[str]
    hours_note: str | None


async def point_entries(
    session: AsyncSession, dataset_id: UUID, point_ids: Sequence[str], language: Language
) -> dict[str, Entry]:
    """Each point's entry in `language`, or in Azerbaijani when it has none. Where the two
    give different hours, the Azerbaijani ones are shown and cited."""
    rows = await session.execute(
        select(ServicePoint, Passage, Page)
        .join(Passage, Passage.service_point_id == ServicePoint.id)
        .join(Page, Passage.page_id == Page.id)
        .where(
            ServicePoint.dataset_id == dataset_id,
            ServicePoint.point_id.in_(point_ids),
            ServicePoint.language.in_([language, "az"]),
        )
        .options(defer(Passage.embedding), defer(Passage.lexical), defer(Page.blocks))
    )
    copies: dict[str, dict[str, Any]] = {}
    for row in rows:
        copies.setdefault(row[0].point_id, {})[row[0].language] = row
    entries = {}
    for point_id, by_language in copies.items():
        own = by_language.get(language) or by_language["az"]
        main = by_language.get("az") or own
        hours, note = hours_shown(main[0].opening_hours, own[0].opening_hours, language)
        source = main if note else own
        entries[point_id] = Entry(own[0], source[1], source[2], hours, note)
    return entries


async def has_points(session: AsyncSession, dataset_id: UUID) -> bool:
    query = select(ServicePoint.id).where(ServicePoint.dataset_id == dataset_id).limit(1)
    return (await session.execute(query)).first() is not None
