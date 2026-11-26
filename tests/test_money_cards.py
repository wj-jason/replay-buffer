import pytest

from replay_buffer.cards import card, cards
from replay_buffer.money import fmt, to_cents


@pytest.mark.parametrize(
    ("text", "cents"),
    [("$0.05", 5), ("$4", 400), ("$0", 0), ("$12.35", 1235), ("$1,234.50", 123450), ("0.1", 10)],
)
def test_to_cents(text: str, cents: int) -> None:
    assert to_cents(text) == cents


@pytest.mark.parametrize("text", ["", "$", "abc", "$0.005"])
def test_to_cents_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        to_cents(text)


def test_fmt() -> None:
    assert fmt(-484) == "-$4.84"
    assert fmt(5) == "$0.05"
    assert fmt(0) == "$0.00"


@pytest.mark.parametrize(
    ("token", "out"), [("D10", "Td"), ("CA", "Ac"), ("S2", "2s"), ("HQ", "Qh"), ("C9", "9c")]
)
def test_card(token: str, out: str) -> None:
    assert card(token) == out


@pytest.mark.parametrize("token", ["T10", "DT", "D1", "D", "", "X"])
def test_card_rejects(token: str) -> None:
    with pytest.raises(ValueError):
        card(token)


def test_cards() -> None:
    assert cards("C5 D10 CQ") == ("5c", "Td", "Qc")
    assert cards("X X") is None
    for bad in ("X CA", "CA CA", ""):
        with pytest.raises(ValueError):
            cards(bad)
