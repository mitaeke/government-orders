"""Small numeric helpers shared by extraction and dedup."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def to_decimal(s) -> Decimal | None:
    if s is None or s == "":
        return None
    try:
        return Decimal(str(s))
    except (InvalidOperation, ValueError):
        return None


def significant_digits(amount) -> int:
    """Digits that carry information: 14,41,04,00,000 → '144104' → 6; 12,00,00,000 → 2."""
    d = to_decimal(amount)
    if d is None or d == 0:
        return 0
    digits = format(d.normalize(), "f").replace(".", "").lstrip("0").rstrip("0")
    return len(digits)
