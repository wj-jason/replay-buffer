from __future__ import annotations

import pytest

from replay_buffer.equity import equity, strength


@pytest.mark.parametrize(
    ("better", "worse"),
    [
        ("As Ks Qs Js Ts 2d 3c", "9h 9d 9c 9s 2h 3d 4c"),  # straight flush > quads
        ("9h 9d 9c 9s 2h 3d 4c", "Ah Ad Ac Kh Kd 2c 3s"),  # quads > full house
        ("Ah Ad Ac Kh Kd 2c 3s", "2h 7h 9h Jh Kh As Ad"),  # full house > flush
        ("2h 7h 9h Jh Kh As Ad", "Ts Jd Qc Kh Ah 2c 3c"),  # flush > straight
        ("5c 4d 3h 2s As 9c 9d", "Ah Ad Ac Kh Qd 2c 3s"),  # wheel > trips
        ("6c 5c 4d 3h 2s As Kd", "5c 4d 3h 2s As 9c 9d"),  # six-high straight > wheel
        ("Ah Ad Kc Ks 2c 3s 9d", "Ah Ad Qc Qs Kc 3s 9d"),  # two pair: kings up
        ("Ah Ad Kc Qs 9c 3s 2d", "Ah Ad Kc Qs 8c 3s 2d"),  # pair: fifth kicker wins
        ("Ah Kd Qc Js 9c 3s 2d", "Ah Kd Qc Js 8c 3s 2d"),  # high card kickers
    ],
)
def test_strength_order(better: str, worse: str) -> None:
    assert strength(better.split()) > strength(worse.split())


def test_board_plays_is_a_tie() -> None:
    board = ["As", "Ks", "Qs", "Js", "Ts"]
    assert strength(["2c", "3d", *board]) == strength(["4c", "5d", *board])


def test_river_equity_is_the_result() -> None:
    assert equity([("Ah", "Ad"), ("Kh", "Kd")], ["2c", "7d", "9s", "Jc", "3h"]) == (1.0, 0.0)
    assert equity([("Ah", "Kd"), ("Ac", "Kh")], ["2c", "7d", "9s", "Jc", "3h"]) == (0.5, 0.5)


def test_turn_equity_counts_outs() -> None:
    # set vs overpair on 9-7-2-3: the overpair has 2 aces of 44 rivers
    eq = equity([("Ah", "Ad"), ("9c", "9d")], ["9s", "7h", "2c", "3d"])
    assert eq[0] == pytest.approx(2 / 44)


def test_preflop_equity_matches_known_values() -> None:
    aa, kk = equity([("Ah", "Ad"), ("Kh", "Kd")])
    assert aa == pytest.approx(0.8195, abs=0.01)  # AA vs KK ~ 82%
    ak, _qq = equity([("As", "Kd"), ("Qh", "Qc")])
    assert ak == pytest.approx(0.431, abs=0.01)  # AKo vs QQ ~ 43%
    assert aa + kk == pytest.approx(1)


def test_three_way_sums_to_one() -> None:
    eq = equity([("Ah", "Ad"), ("Kh", "Kd"), ("7c", "2s")], ["Qs", "8d", "3c"])
    assert sum(eq) == pytest.approx(1)
    assert eq[0] > eq[1] > eq[2]


def test_deterministic() -> None:
    hands = [("Ah", "Kh"), ("Qs", "Qd")]
    assert equity(hands) == equity(hands)


def test_rejects_duplicates() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        equity([("Ah", "Ad"), ("Ah", "Kd")])


@pytest.mark.parametrize(
    ("cards", "words"),
    [
        ("8h Jc 4c 8c 3s 5h 5s", "two pair, Eights and Fives"),
        ("3c 3h 4c 8c 3s 5h 5s", "a full house, Threes full of Fives"),
        ("Ah 2d 3c 4s 5h 9c Kd", "a straight, Ace to Five"),
        ("As Ks Qs Js Ts 2d 3c", "a Royal Flush"),
        ("6h 6d Kc 8s 2c 3d 9h", "a pair of Sixes"),
        ("Ah Kd 9c 7s 2c 3d 5h", "high card Ace"),
        ("2h 7h 9h Jh Kh As Ad", "a flush, King high"),
    ],
)
def test_describe(cards: str, words: str) -> None:
    from replay_buffer.equity import describe

    assert describe(cards.split()) == words
