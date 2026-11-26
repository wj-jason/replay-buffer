"""Money strings in hand histories ("$0.05", "$4", "$1,234.50") <-> integer cents."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

_STRIP = "$€£ ,"


def to_cents(text: str) -> int:
    """Parse an amount like ``"$0.05"`` into cents. Fractions of a cent are an error."""
    raw = text.strip()
    cleaned = "".join(ch for ch in raw if ch not in _STRIP)
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"not an amount: {text!r}") from None
    cents = value * 100
    if cents != cents.to_integral_value():
        raise ValueError(f"amount has fractions of a cent: {text!r}")
    return int(cents)


def fmt(cents: int) -> str:
    """Format cents as ``-$4.84`` / ``$0.05``."""
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) // 100}.{abs(cents) % 100:02d}"
