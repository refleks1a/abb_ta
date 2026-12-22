"""The words around a list of places, written here in each language.

The answer model never writes a location reply: the distances would tell it where the user
is, and the addresses, hours and distances are facts to copy, not to phrase.
"""

from collections.abc import Sequence

from abb_rag.guardrails import Language
from abb_rag.places import Feature

ASK_WHERE: dict[Language, str] = {
    "az": "Harada axtarım? Rayonun, qəsəbənin və ya metro stansiyasının adını yazın, "
    "yaxud yerinizi paylaşın.",
    "en": "Where should I look? Name a district, settlement or metro station, or share your "
    "location.",
    "ru": "Где искать? Назовите район, посёлок или станцию метро или поделитесь "
    "своим местоположением.",
}

UNKNOWN_PLACE: dict[Language, str] = {
    "az": "Bankın ünvanlarında bu yeri tapmadım. Yaxınlıqdakı rayonun, qəsəbənin və ya metro "
    "stansiyasının adını yazın, yaxud yerinizi paylaşın.",
    "en": "I couldn't find that place in the bank's addresses. Name a nearby district, "
    "settlement or metro station, or share your location.",
    "ru": "Я не нашёл это место в адресах банка. Назовите ближайший район, посёлок или "
    "станцию метро или поделитесь своим местоположением.",
}

_KINDS: dict[Language, dict[str, str]] = {
    "az": {
        "atm": "bankomatları",
        "branch": "filialları",
        "payment_terminal": "ödəniş terminalları",
    },
    "en": {"atm": "ATMs", "branch": "branches", "payment_terminal": "payment terminals"},
    "ru": {"atm": "банкоматы", "branch": "филиалы", "payment_terminal": "платёжные терминалы"},
}

FEATURE_NAMES: dict[Language, dict[Feature, str]] = {
    "az": {
        Feature.CASH_IN: "nağd pul qəbulu",
        Feature.WEEKENDS: "həftəsonu işləyir",
        Feature.ALL_DAY: "24/7",
        Feature.SAFE_BOX: "seyf",
    },
    "en": {
        Feature.CASH_IN: "cash-in",
        Feature.WEEKENDS: "open on weekends",
        Feature.ALL_DAY: "24/7",
        Feature.SAFE_BOX: "safe boxes",
    },
    "ru": {
        Feature.CASH_IN: "приём наличных",
        Feature.WEEKENDS: "работает в выходные",
        Feature.ALL_DAY: "24/7",
        Feature.SAFE_BOX: "сейфовые ячейки",
    },
}

_NEAR_AREA: dict[Language, str] = {
    "az": "{area}: ən yaxın ABB {kind}",
    "en": "{area}: nearest ABB {kind}",
    "ru": "{area}: ближайшие {kind} ABB",
}
_NEAR_USER: dict[Language, str] = {
    "az": "Sizə ən yaxın ABB {kind}",
    "en": "ABB {kind} nearest to you",
    "ru": "Ближайшие к вам {kind} ABB",
}
_NONE_INSIDE: dict[Language, str] = {
    "az": "Bankın siyahısında bu ərazinin özündə belə yer yoxdur; ən yaxınları bunlardır.",
    "en": "The bank's list has none in this area itself; these are the closest.",
    "ru": "В самом этом районе таких в списке банка нет; вот ближайшие.",
}
_NOT_LISTED: dict[Language, str] = {
    "az": "Bankın siyahısı bunu göstərmir: {features}.",
    "en": "The bank's list does not say which of them offer this: {features}.",
    "ru": "В списке банка не указано, где есть: {features}.",
}


def title(language: Language, kind: str, features: Sequence[Feature], area: str | None) -> str:
    """For example "Xırdalan: nearest ABB ATMs (cash-in)"; without an area, the user's own
    position is meant."""
    pattern = _NEAR_AREA[language] if area else _NEAR_USER[language]
    text = pattern.format(area=area, kind=_KINDS[language][kind])
    return f"{text} ({feature_list(language, features)})" if features else text


def feature_list(language: Language, features: Sequence[Feature]) -> str:
    return ", ".join(FEATURE_NAMES[language][feature] for feature in features)


def note(language: Language, unknown: Sequence[Feature], none_inside: bool) -> str | None:
    """What the reader should know about the list: a feature the data does not record, or an
    area without any such place."""
    parts = []
    if unknown:
        parts.append(_NOT_LISTED[language].format(features=feature_list(language, unknown)))
    if none_inside:
        parts.append(_NONE_INSIDE[language])
    return " ".join(parts) or None
