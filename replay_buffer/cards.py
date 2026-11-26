"""iPoker card tokens ("D10", "CA", "S2") -> standard two-character cards ("Td", "Ac", "2s")."""

from __future__ import annotations

_RANKS = {str(n): str(n) for n in range(2, 10)} | {
    "10": "T",
    "J": "J",
    "Q": "Q",
    "K": "K",
    "A": "A",
}
_SUITS = {"S": "s", "H": "h", "D": "d", "C": "c"}
HIDDEN = "X"


def card(token: str) -> str:
    """Convert one token: suit letter first, then rank (10, not T)."""
    if len(token) < 2 or token[0] not in _SUITS or token[1:] not in _RANKS:
        raise ValueError(f"not a card: {token!r}")
    return _RANKS[token[1:]] + _SUITS[token[0]]


def cards(text: str) -> tuple[str, ...] | None:
    """Convert a space-separated list. Returns None if every card is hidden (``X X``)."""
    tokens = text.split()
    if not tokens:
        raise ValueError("empty card list")
    if all(t == HIDDEN for t in tokens):
        return None
    if HIDDEN in tokens:
        raise ValueError(f"partly hidden cards: {text!r}")
    out = tuple(card(t) for t in tokens)
    if len(set(out)) != len(out):
        raise ValueError(f"duplicate card in {text!r}")
    return out
