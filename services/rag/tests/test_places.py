"""Areas are found in the points' own addresses, and points are filtered and ranked."""

from types import SimpleNamespace

import pytest

from abb_rag.guardrails import Language
from abb_rag.place_replies import ASK_WHERE, FEATURE_NAMES, UNKNOWN_PLACE, note, title
from abb_rag.places import (
    Feature,
    Point,
    Position,
    _joined,
    distance_m,
    find_area,
    near_stations,
    nearest_points,
    offers,
    words,
)


def point(
    point_id: str,
    address: str,
    latitude: float,
    longitude: float,
    *features: Feature,
    kind: str = "atm",
    name: str = "ATM",
    stations: tuple[str, ...] = (),
) -> Point:
    return Point(
        point_id,
        kind,
        Position(latitude, longitude),
        frozenset(features),
        (words(name),),
        (words(address),),
        tuple(words(station) for station in stations),
    )


POINTS = [
    point("x1", "Xırdalan şəh., H.Əliyev pr. 1", 40.450, 49.755, Feature.CASH_IN),
    point("x2", "Abşeron r. Xırdalan ş., Nizami küç. 4", 40.452, 49.757),
    point("x3", "Хырдалан, ул. Низами 5", 40.451, 49.756, Feature.ALL_DAY),
    point("n1", "Bakı, Nizami rayonu, Q.Qarayev pr. 10", 40.400, 49.940, Feature.CASH_IN),
    point("n2", "Bakı ş., Nizami r-nu, Rüstəm Rüstəmov 5", 40.402, 49.942),
    point("s1", "Bakı, Nizami küçəsi 67", 40.375, 49.840, stations=("28 May",)),
    point("g1", "Gəncə, Nizami küçəsi 3", 40.680, 46.360),
    point("v1", "28 May qəsəbəsi", 40.462, 49.643),
    point("q1", "Qubadlı rayonu", 39.340, 46.580),
    point(
        "b1",
        "Bakı, Əhməd Rəcəbli 2",
        40.409,
        49.871,
        Feature.WEEKENDS,
        kind="branch",
        name="Nərimanov filialı",
    ),
]


@pytest.mark.parametrize(
    ("name", "members", "is_place"),
    [
        ("Xırdalan", {"x1", "x2"}, True),
        ("xirdalanda", {"x1", "x2"}, True),  # without its letters, with an ending
        ("Хырдалан", {"x3"}, True),
        ("Nizami", {"n1", "n2"}, True),  # the district, not the streets
        ("Nizami rayonu", {"n1", "n2"}, True),
        ("ул. Низами", {"x3"}, False),
        ("Nizami küçəsi", {"x2", "s1"}, False),  # near each other; Gəncə's is left out
        ("28 May", {"s1"}, False),  # the station, not a settlement mentioned once
        ("28 May metrosu", {"s1"}, False),
        ("Bakı Nizami", {"n1", "n2"}, True),
        ("Nərimanov", {"b1"}, False),
    ],
)
def test_an_area_is_found_by_name(name: str, members: set[str], is_place: bool) -> None:
    area = find_area(name, POINTS)
    assert area is not None
    assert (set(area.members), area.is_place) == (members, is_place)


@pytest.mark.parametrize("name", ["Paris", "Quba", "Xırdalan metrosu", "metro", "rayonu", ""])
def test_an_unknown_area_is_not_guessed(name: str) -> None:
    assert find_area(name, POINTS) is None  # "Quba" is not Qubadlı


def test_distance_is_measured_along_the_globe() -> None:
    maiden_tower, airport = Position(40.3662, 49.8372), Position(40.4675, 50.0467)
    assert distance_m(maiden_tower, airport) == pytest.approx(21_000, rel=0.02)
    assert distance_m(maiden_tower, maiden_tower) == 0


def test_points_inside_the_area_come_first_and_one_spot_is_one_result() -> None:
    area = find_area("Xırdalan", POINTS)
    assert area is not None
    twin = point("x4", "Xırdalan şəh., H.Əliyev pr. 1", 40.450, 49.755, Feature.CASH_IN)
    found = nearest_points([*POINTS, twin], area.center, 3, area)
    assert {item.point_id for spot in found[:2] for item in spot.points} == {"x1", "x2", "x4"}
    assert [len(spot.points) for spot in found if spot.points[0].point_id == "x1"] == [2]
    assert found[2].points[0].point_id == "x3"  # nearer, but not under that spelling
    # Same address a few metres apart is one spot; another address there is not.
    inside = point("x5", "Xırdalan şəh., H.Əliyev pr. 1", 40.4504, 49.755)
    opposite = point("x6", "Xırdalan şəh., H.Əliyev pr. 2", 40.4504, 49.7555)
    spots = nearest_points([POINTS[0], inside, opposite], area.center, 5)
    assert sorted(len(spot.points) for spot in spots) == [1, 2]


def test_from_the_user_only_distance_counts() -> None:
    found = nearest_points(POINTS, Position(40.401, 49.941), 2)
    assert {spot.points[0].point_id for spot in found} == {"n1", "n2"}
    assert found[0].distance < 200


def test_a_branch_named_after_the_area_comes_first() -> None:
    closer = point("b2", "Bakı, Nərimanov r., 5", 40.4000, 49.8600, kind="branch", name="Mərkəz")
    area = find_area("Nərimanov", [*POINTS, closer])
    assert area is not None
    found = nearest_points([closer, POINTS[-1]], area.center, 2, area)
    assert found[0].points[0].point_id == "b1"


def test_open_all_day_counts_as_open_on_weekends() -> None:
    assert offers(POINTS[2], [Feature.WEEKENDS])
    assert not offers(POINTS[0], [Feature.WEEKENDS])
    assert not offers(POINTS[2], [Feature.WEEKENDS, Feature.CASH_IN])


@pytest.mark.parametrize(
    ("hours", "weekends"),
    [
        (["Bazar ertəsi – Cümə: 09:00 - 17:00"], False),  # Monday, not Sunday
        (["Bazar ertəsi – Cümə: 09:00 - 17:00", "Şənbə: 10:00 - 14:00"], True),
        (["Şənbə, bazar: bağlıdır"], False),
    ],
)
def test_weekend_hours_count_without_the_label(hours: list[str], weekends: bool) -> None:
    copy = SimpleNamespace(
        language="az",
        kind="department",
        name="ASAN 1",
        address="Bakı",
        latitude=40.4,
        longitude=49.8,
        features=["ADM"],
        metro_stations=["Sahil (8 dəqiqə)"],
        opening_hours=hours,
    )
    joined = _joined("d1", [copy])
    assert (Feature.WEEKENDS in joined.features) is weekends
    assert joined.stations == (("sahil",),)


def test_a_station_a_long_walk_away_is_ignored() -> None:
    assert near_stations(["Sahil (8 dəqiqə)", "İnşaatçılar (39 dəqiqə)", "28 May"]) == [
        "Sahil",
        "28 May",
    ]


@pytest.mark.parametrize("language", ["az", "en", "ru"])
def test_every_reply_is_worded_in_every_language(language: Language) -> None:
    assert ASK_WHERE[language] != UNKNOWN_PLACE[language]
    assert set(FEATURE_NAMES[language]) == set(Feature)
    for kind in ("atm", "branch", "payment_terminal"):
        text = title(language, kind, [Feature.CASH_IN], "Xırdalan")
        assert text.startswith("Xırdalan: ")
        assert "{" not in text + title(language, kind, [], None)
    assert note(language, [], False) is None
    assert FEATURE_NAMES[language][Feature.SAFE_BOX] in str(
        note(language, [Feature.SAFE_BOX], True)
    )
