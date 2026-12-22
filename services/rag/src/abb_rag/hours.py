"""Opening hours when the bank's language versions disagree.

The Azerbaijani page is the one kept up to date: it is the only one with every label, and
eight of 87 branches and departments have other hours in English. Its hours are then shown,
with the day names translated here, and the reader is told that the other page differs.
"""

import re
from collections.abc import Sequence

from abb_rag.guardrails import Language

_TIME = re.compile(r"\d{1,2}[:.]\d{2}")
# Longest names first: "Bazar ertəsi" is Monday, "Bazar" Sunday.
_DAYS: dict[str, dict[Language, str]] = {
    "Bazar ertəsi": {"en": "Monday", "ru": "Понедельник"},
    "Çərşənbə axşamı": {"en": "Tuesday", "ru": "Вторник"},
    "Cümə axşamı": {"en": "Thursday", "ru": "Четверг"},
    "Çərşənbə": {"en": "Wednesday", "ru": "Среда"},
    "Cümə": {"en": "Friday", "ru": "Пятница"},
    "Şənbə": {"en": "Saturday", "ru": "Суббота"},
    "Bazar": {"en": "Sunday", "ru": "Воскресенье"},
    "Nahar fasiləsi": {"en": "Lunch break", "ru": "Перерыв"},
    "Yalnız ASAN xidmət mərkəzinə olunan vətəndaş müraciətləri ilə bağlı bank xidmətləri": {
        "en": "only banking services for applications to the ASAN service center",
        "ru": "только банковские услуги по обращениям в центр «ASAN xidmət»",
    },
}
_NAMES = re.compile("|".join(sorted(map(re.escape, _DAYS), key=len, reverse=True)))
_DIFFERS: dict[Language, str] = {
    "az": "",
    "en": "Hours from the bank's Azerbaijani page; its English page differs ({other}). "
    "Call to confirm.",
    "ru": "Часы с азербайджанской страницы банка; на русской указано иначе ({other}). "
    "Уточните по телефону.",
}


def _times(hours: Sequence[str]) -> list[str]:
    """The times stated, in order: what two language versions must share."""
    return [time.replace(".", ":").zfill(5) for line in hours for time in _TIME.findall(line)]


def hours_shown(
    main: Sequence[str], own: Sequence[str], language: Language
) -> tuple[list[str], str | None]:
    """The hours to show in `language`, and a note when its page (`own`) contradicts the
    Azerbaijani one (`main`). Different wording of the same times is no contradiction."""
    if language == "az" or not main or _times(main) == _times(own):
        return list(own or main), None
    translated = [_NAMES.sub(lambda match: _DAYS[match.group()][language], line) for line in main]
    return translated, _DIFFERS[language].format(other="; ".join(own) or "—")
