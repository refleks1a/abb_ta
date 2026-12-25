"""Remove card numbers and IBANs from a question before it is stored or sent anywhere.

Only numbers that pass their check digits are removed: the Luhn check for payment cards and
the mod-97 check for IBANs. That keeps amounts, phone numbers, dates and product codes,
which match the same shapes but almost never pass the checks.
"""

import re
from collections.abc import Callable

from abb_contracts.chat import Redaction

CARD_MARK = "[card number removed]"
IBAN_MARK = "[IBAN removed]"

# 13 to 19 digits, optionally grouped by single spaces or dashes, not touching other digits.
_CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
# Country code, check digits, then 11 to 30 letters or digits, optionally grouped by spaces.
# ASCII only: ignoring case, `[A-Z]` would also take "İ", which has no place in an IBAN.
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b", re.IGNORECASE | re.ASCII)


def luhn_valid(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def iban_valid(text: str) -> bool:
    compact = text.replace(" ", "").upper()
    rearranged = compact[4:] + compact[:4]
    number = "".join(str(int(char, 36)) for char in rearranged)
    return int(number) % 97 == 1


def _card_valid(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    return 13 <= len(digits) <= 19 and luhn_valid(digits)


def _iban_valid(text: str) -> bool:
    return 15 <= len(text.replace(" ", "")) <= 34 and iban_valid(text)


def _valid_prefix(text: str, valid: Callable[[str], bool]) -> str | None:
    """The longest prefix of a match that passes its check, cutting at group separators. A
    match can run on into the next word or number ("GB82 … 32 and", "4111 … 1111 2026")."""
    candidate = text
    while candidate:
        if valid(candidate):
            return candidate
        cut = max(candidate.rfind(" "), candidate.rfind("-"))
        if cut <= 0:
            return None
        candidate = candidate[:cut]
    return None


def redact(question: str) -> tuple[str, list[Redaction]]:
    """The question with card numbers and IBANs replaced by markers, and what was removed.
    IBANs go first: their long digit runs could otherwise pass for a card number."""
    found: set[Redaction] = set()

    def replacer(
        valid: Callable[[str], bool], mark: str, kind: Redaction
    ) -> Callable[[re.Match[str]], str]:
        def replace(match: re.Match[str]) -> str:
            text = match.group()
            prefix = _valid_prefix(text, valid)
            if prefix is None:
                return text
            found.add(kind)
            return mark + text[len(prefix) :]

        return replace

    cleaned = _IBAN.sub(replacer(_iban_valid, IBAN_MARK, Redaction.IBAN), question)
    cleaned = _CARD.sub(replacer(_card_valid, CARD_MARK, Redaction.CARD_NUMBER), cleaned)
    return cleaned, sorted(found)
