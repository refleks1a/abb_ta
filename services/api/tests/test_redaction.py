"""Card numbers and IBANs are removed only when they pass their check digits."""

import pytest

from abb_api.redaction import CARD_MARK, IBAN_MARK, redact
from abb_contracts.chat import Redaction


@pytest.mark.parametrize(
    ("question", "cleaned", "removed"),
    [
        ("Kartım 4111 1111 1111 1111 bloklanıb", f"Kartım {CARD_MARK} bloklanıb", ["card_number"]),
        ("4111-1111-1111-1111?", f"{CARD_MARK}?", ["card_number"]),
        ("card 4111 1111 1111 1111 2026", f"card {CARD_MARK} 2026", ["card_number"]),
        ("GB82 WEST 1234 5698 7654 32 and more", f"{IBAN_MARK} and more", ["iban"]),
        ("az03 nabz 0135 0100 0000 0000 2944", IBAN_MARK, ["iban"]),
        (
            "Kart 4111111111111111, IBAN GB82WEST12345698765432.",
            f"Kart {CARD_MARK}, IBAN {IBAN_MARK}.",
            ["card_number", "iban"],
        ),
    ],
)
def test_valid_numbers_are_removed(question: str, cleaned: str, removed: list[str]) -> None:
    assert redact(question) == (cleaned, [Redaction(value) for value in removed])


@pytest.mark.parametrize(
    "question",
    [
        "4111 1111 1111 1112",  # fails the Luhn check
        "GB00 WEST 1234 5698 7654 32",  # fails the mod-97 check
        "+994 (12) 493 00 91, 994124930091",
        "Kredit 300 - 30 000 AZN, 21.12.2026, SWIFT IBAZAZ2X, AZ1005 Bakı",
        "TamKart Classic 18.40% - 41.60%",
        "Kart AZ21 İstanbulda bankomat var",  # an IBAN's shape, but for the "İ"
        "FS12 İstanbul filialı haradadır",
    ],
)
def test_other_numbers_are_kept(question: str) -> None:
    assert redact(question) == (question, [])
