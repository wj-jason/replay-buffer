from datetime import datetime

import pytest

from replay_buffer.model import Action, ActionType, Hand, Seat, Session, Street
from replay_buffer.parse import parse_string
from replay_buffer.replay import ReplayError, replay
from tests.conftest import ALPHARD, hand

# gamecode -> (player, uncalled cents) for every hand with a returned bet.
UNCALLED = {
    2522771495: ("DJTDAWG", 10),  # flop c-bet, all fold
    2522771961: ("pokersatan00", 110),  # river bet, all fold
    2522772032: ("DJTDAWG", 276),  # flop shove, hero folds
    2522772322: ("Highvalue", 40),  # preflop raise to 0.50, all fold
    2522772674: ("pokersatan00", 50),  # preflop raise to 0.60, all fold
}


@pytest.mark.parametrize("gamecode", [h for h in UNCALLED])
def test_uncalled_bets(alphard: Session, gamecode: int) -> None:
    rp = replay(hand(alphard, gamecode))
    who, amount = UNCALLED[gamecode]
    assert rp.uncalled[who] == amount
    assert rp.uncalled_total == amount


def test_uncalled_heads_up(elgafar: Session) -> None:
    rp = replay(elgafar.hands[0])  # hero SB raises to 0.20, BB folds
    assert rp.uncalled == {"pokersatan00": 0, "offpolicy": 10}


def test_no_uncalled_when_called_all_in(alphard: Session) -> None:
    rp = replay(hand(alphard, 2522772639))
    assert rp.uncalled_total == 0
    assert rp.allin == {"DJTDAWG"}  # hero calls with 1.80 behind
    assert rp.showdown
    assert rp.total_pot == 1018


def test_raise_is_raise_to(alphard: Session) -> None:
    rp = replay(hand(alphard, 2522772639))
    by_no = {s.action.no: s for s in rp.steps}
    # Preflop: SB pokersatan00 posted 0.05 and raises to 0.40 -> adds 0.35.
    assert (by_no[6].added, by_no[6].amount_to) == (35, 40)
    # Flop: DJTDAWG bet 0.50, raises to 4.44 (all-in) -> adds 3.94.
    assert (by_no[14].added, by_no[14].amount_to, by_no[14].is_allin) == (394, 444, True)
    # Hero raised to 2.10 and calls 2.34 more -> 4.44, with 1.80 left behind.
    assert (by_no[15].added, by_no[15].amount_to, by_no[15].is_allin) == (234, 444, False)


def test_extra_live_post_counts_toward_preflop(alphard: Session) -> None:
    # Seat 8 posts 0.05 as type 1 alongside the real SB, then calls 0.05 to 0.10.
    rp = replay(hand(alphard, 2522771495))
    assert rp.contributed["DJTDAWG"] == 20  # 0.05 post + 0.05 call + 0.10 flop bet
    assert rp.street_pot[Street.PREFLOP] == 40
    assert rp.street_pot[Street.FLOP] == 10


def test_street_pots(alphard: Session) -> None:
    rp = replay(hand(alphard, 2522771925))
    assert rp.street_pot == {Street.PREFLOP: 45, Street.FLOP: 0, Street.TURN: 44, Street.RIVER: 0}


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        # call that doesn't reach the bet faced
        (
            'player="offpolicy" sum="$0.90" type="3"',
            'player="offpolicy" sum="$0.80" type="3"',
            "calls to",
        ),
        # check while facing a bet
        (
            'player="HoChiFette" sum="$0" type="4"',
            'player="HoChiFette" sum="$0.10" type="4"',
            "CHECK with sum",
        ),
        # raise that isn't above the current bet (would be the case if sums were additive)
        (
            'player="DJTDAWG" sum="$1" type="23"',
            'player="DJTDAWG" sum="$0.15" type="23"',
            "not above",
        ),
    ],
)
def test_broken_semantics_raise(old: str, new: str, match: str) -> None:
    text = ALPHARD.read_text()
    assert old in text
    session = parse_string(text.replace(old, new, 1))
    with pytest.raises(ReplayError, match=match):
        for h in session.hands:
            replay(h)


def _allin_hand(shove: int, stack: int) -> Hand:
    """Preflop: A posts 5, B posts 10, A raises to 60, B goes all-in adding ``shove``.

    Shaped on a real hand (type 7 seen 2026-11-26): ``sum`` is the chips added.
    """
    seats = tuple(
        Seat(n, i + 1, stk, i == 0, 0, 0, 0, None)
        for i, (n, stk) in enumerate([("A", 2000), ("B", stack)])
    )
    acts = [
        (1, Street.BLINDS, "A", ActionType.POST_SB, 5),
        (2, Street.BLINDS, "B", ActionType.POST_BB, 10),
        (3, Street.PREFLOP, "A", ActionType.RAISE, 60),
        (4, Street.PREFLOP, "B", ActionType.ALLIN, shove),
    ]
    return Hand(1, datetime(2026, 1, 1), seats, tuple(Action(*a) for a in acts), None, None,
                None, frozenset({"A", "B"}))  # fmt: skip


@pytest.mark.parametrize(
    ("shove", "kind"),
    [(64, ActionType.RAISE), (50, ActionType.CALL), (30, ActionType.CALL)],
)
def test_allin_resolves_to_raise_or_call(shove: int, kind: ActionType) -> None:
    step = replay(_allin_hand(shove, stack=10 + shove)).steps[-1]
    assert step.kind is kind and step.is_allin
    assert step.added == shove and step.amount_to == 10 + shove


def test_allin_must_be_the_whole_stack() -> None:
    with pytest.raises(ReplayError, match="all-in for 64"):
        replay(_allin_hand(64, stack=500))
