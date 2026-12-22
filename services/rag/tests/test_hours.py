"""Hours follow the Azerbaijani page when the language versions disagree."""

import pytest

from abb_rag.hours import hours_shown

AZ = ["Bazar ertəsi – Cümə: 09:00-17:00", "Şənbə: 10:00-14:00"]


def test_missing_saturday_hours_are_shown_and_explained() -> None:
    hours, note = hours_shown(AZ, ["Mon – Fri, 09:00-17:00"], "en")
    assert hours == ["Monday – Friday: 09:00-17:00", "Saturday: 10:00-14:00"]
    assert note is not None
    assert "Mon – Fri, 09:00-17:00" in note
    hours, note = hours_shown(AZ, ["Понедельник – Пятница: 09:00 -17:00"], "ru")
    assert hours == ["Понедельник – Пятница: 09:00-17:00", "Суббота: 10:00-14:00"]
    assert note is not None


@pytest.mark.parametrize(
    "own",
    [
        ["Mon – Fri, 9:00-17:00", "Sat 10.00 - 14:00"],  # other words, same times
        ["Monday - Friday: 09:00 - 17:00", "Saturday: 10:00 - 14:000"],  # a typo on the page
    ],
)
def test_the_same_times_in_other_words_are_no_contradiction(own: list[str]) -> None:
    assert hours_shown(AZ, own, "en") == (own, None)


def test_every_day_is_told_apart() -> None:
    days = "Bazar ertəsi, Çərşənbə axşamı, Çərşənbə, Cümə axşamı, Cümə, Şənbə, Bazar: 09:00"
    [line], _ = hours_shown([days], [], "en")
    assert line == "Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday: 09:00"


def test_azerbaijani_and_missing_hours_stay_as_they_are() -> None:
    assert hours_shown(AZ, AZ, "az") == (AZ, None)
    assert hours_shown([], ["24/7"], "en") == (["24/7"], None)
    assert hours_shown([], [], "en") == ([], None)
